"""The owner web dashboard: every server SYKE is in, their channels and chats, and controls.

Locked to SYKE_OWNER_IDS through Discord OAuth. Runs in the bot's own event loop, so handlers can
touch discord.py objects directly. Turned on only when a client id, secret and session secret are set
(see Settings.web_enabled); otherwise the bot runs exactly as before.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import quote, urlencode
from typing import Awaitable, Callable, Optional

import discord
import httpx
from aiohttp import web

from . import blacklist
from . import web_auth as auth
from .moderation import KINDS, human_duration, parse_duration
from .yap import gif_keywords

log = logging.getLogger("syke.web")

# Giphy page links carry the media id as the last token; Tenor "view" links don't expose a
# usable direct-media URL without the API, so those fall back to a labelled tile.
_GIPHY_ID = re.compile(r"giphy\.com/(?:gifs|embed|media)/(?:.*-)?([A-Za-z0-9]{6,})", re.IGNORECASE)
_GIF_DIRECT_HOSTS = ("media.tenor.co", "c.tenor.com", "media.tenor.com", "media.giphy.com",
                     "i.giphy.com", "media0.giphy.com", "media1.giphy.com", "media2.giphy.com",
                     "media3.giphy.com", "media4.giphy.com")


def gif_image_url(url: str) -> str | None:
    """Best directly-loadable image URL for a mined GIF link, or None if we only have a page link.

    A bare ``tenor.com/view/...`` link is an HTML page, not an image, so painting it to a canvas
    yields a black box; for those we return None and the UI shows a labelled placeholder instead.
    """
    low = (url or "").lower()
    if low.endswith((".gif", ".webp", ".mp4")):
        return url
    if any(h in low for h in _GIF_DIRECT_HOSTS):
        return url
    m = _GIPHY_ID.search(url or "")
    if m:
        return f"https://media.giphy.com/media/{m.group(1)}/giphy.gif"
    return None


def gif_label(url: str) -> str:
    """A short readable name for a GIF from its slug, e.g. 'happy dance'."""
    words = [w for w in sorted(gif_keywords(url or "")) if w][:4]
    return " ".join(words) or "GIF"

MESSAGES_SHOWN = 60
POLICY_DATE = "25 November 2026"
STORED_PREVIEW = 40
MEDIA_SCAN = 200
BRAND = "#FFC738"

# Filters the sidebar channel list as you type, hiding empty category headers. Shared by the
# chat and media views (both carry the sidebar).
SIDEBAR_JS = (
    "var _s=document.getElementById('chsearch');"
    "if(_s){_s.addEventListener('input',function(){var q=_s.value.toLowerCase();"
    "document.querySelectorAll('#chlist .dc-ch').forEach(function(el){"
    "el.style.display=el.textContent.toLowerCase().indexOf(q)>-1?'':'none';});"
    "document.querySelectorAll('#chlist .dc-cat').forEach(function(c){var n=c.nextElementSibling,a=false;"
    "while(n&&!n.classList.contains('dc-cat')){if(n.classList.contains('dc-ch')&&n.style.display!=='none')a=true;"
    "n=n.nextElementSibling;}c.style.display=a?'':'none';});});}"
)

# A Discord-style media viewer: click any image/GIF/video (in chat, in the media tab, or a search result) to open
# it full-screen, with ← → to browse everything on the page, Esc / click-away to close, and open/download links.
LIGHTBOX_JS = (
    "(function(){var items=[],idx=0,box,stage;"
    "function build(){box=document.createElement('div');box.className='lb';box.hidden=true;"
    "box.innerHTML=\"<span class='lb-count'></span><button class='lb-x' aria-label='Close'>\\u00d7</button>\"+"
    "\"<button class='lb-nav lb-prev' aria-label='Previous'>\\u2039</button><div class='lb-stage'></div>\"+"
    "\"<button class='lb-nav lb-next' aria-label='Next'>\\u203a</button>\"+"
    "\"<div class='lb-bar'><span class='lb-cap'></span><span class='lb-act'>\"+"
    "\"<a class='lb-jump'>Go to message \\u21aa</a>\"+"
    "\"<a class='lb-open' target='_blank' rel='noreferrer'>Open original \\u2197</a>\"+"
    "\"<a class='lb-dl'>Download \\u2b07</a></span></div>\";document.body.appendChild(box);"
    "stage=box.querySelector('.lb-stage');"
    "box.querySelector('.lb-x').onclick=close;"
    "box.querySelector('.lb-prev').onclick=function(e){e.stopPropagation();step(-1);};"
    "box.querySelector('.lb-next').onclick=function(e){e.stopPropagation();step(1);};"
    "box.addEventListener('click',function(e){if(e.target===box||e.target===stage)close();});}"
    "function show(){var it=items[idx];if(!it)return;var full=it.dataset.lb,type=it.dataset.lbType||'image',"
    "open=it.dataset.lbOpen||full;"
    "stage.innerHTML=type==='video'?\"<video src='\"+full+\"' controls autoplay playsinline></video>\""
    ":\"<img src='\"+full+\"' alt=''>\";"
    "box.querySelector('.lb-open').href=open;box.querySelector('.lb-dl').href=full;"
    "var jl=box.querySelector('.lb-jump');if(it.dataset.lbJump){jl.href=it.dataset.lbJump;jl.style.display='';}"
    "else{jl.style.display='none';}"
    "box.querySelector('.lb-cap').textContent=it.dataset.lbCap||'';"
    "box.querySelector('.lb-count').textContent=items.length>1?(idx+1)+' / '+items.length:'';"
    "box.querySelector('.lb-prev').style.visibility=idx>0?'':'hidden';"
    "box.querySelector('.lb-next').style.visibility=idx<items.length-1?'':'hidden';}"
    "function openAt(el){items=[].slice.call(document.querySelectorAll('[data-lb]'));idx=items.indexOf(el);"
    "if(idx<0)return;box.hidden=false;document.body.style.overflow='hidden';show();}"
    "function close(){box.hidden=true;document.body.style.overflow='';stage.innerHTML='';}"
    "function step(d){var n=idx+d;if(n<0||n>=items.length)return;idx=n;show();}"
    "build();"
    "document.addEventListener('click',function(e){var el=e.target.closest('[data-lb]');if(!el)return;"
    "e.preventDefault();openAt(el);});"
    "document.addEventListener('keydown',function(e){if(box.hidden)return;"
    "if(e.key==='Escape')close();else if(e.key==='ArrowLeft')step(-1);else if(e.key==='ArrowRight')step(1);});})();"
)

SEARCH_JS = r"""
(function(){
var f=document.querySelector('.ch-search'); if(!f) return;
var inp=f.querySelector('input[name=q]'); if(!inp) return;
var btn=f.querySelector('.srch-ops'), menu=f.querySelector('.srch-menu');
if(btn&&menu){
  btn.addEventListener('click',function(e){e.preventDefault();menu.hidden=!menu.hidden;if(!menu.hidden)inp.focus();});
  menu.querySelectorAll('[data-op]').forEach(function(b){b.addEventListener('click',function(e){e.preventDefault();
    var v=inp.value; if(v&&!/\s$/.test(v)) v+=' '; inp.value=v+b.dataset.op; menu.hidden=true; inp.focus(); update();});});
  document.addEventListener('click',function(e){if(!f.contains(e.target))menu.hidden=true;});
}
var base=(f.getAttribute('action')||'').split('/c/')[0];
var box=document.createElement('div'); box.className='srch-sugg'; box.hidden=true;
(f.querySelector('.srch-wrap')||f).appendChild(box);
var items=[], sel=-1, timer=null, seq=0;
var FILTERS=[['from:','from:','messages from a user'],['mentions:','mentions:','mentions a user'],
  ['has:','has:','image, video, link, file…'],['in:','in:','in a channel'],
  ['before:','before:','before a date (YYYY-MM-DD)'],['after:','after:','after a date'],
  ['on:','on:','on a date'],['pinned:true','pinned:true','pinned messages']];
var HAS=['image','video','audio','file','link','embed','sticker','gif'];
function esc(s){return String(s).replace(/[&<>]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;'}[c];});}
function close(){box.hidden=true; items=[]; sel=-1;}
function bounds(){var v=inp.value,c=inp.selectionStart==null?v.length:inp.selectionStart,s=0,q=false;
  for(var i=0;i<c;i++){var ch=v[i]; if(ch==='"')q=!q; else if(ch===' '&&!q)s=i+1;} return [s,c];}
function token(){var b=bounds(); return inp.value.slice(b[0],b[1]);}
function render(){ if(!items.length){close();return;} if(sel>=items.length)sel=items.length-1;
  box.innerHTML=items.map(function(it,i){
    var ic=it.icon?("<img class='si-av' src='"+esc(it.icon)+"' alt=''>"):("<span class='si-g'>"+esc(it.glyph||'⌕')+"</span>");
    return "<div class='si"+(i===sel?' on':'')+"' data-i='"+i+"'>"+ic+"<span class='si-l'>"+esc(it.label)+"</span>"+
      (it.sub?("<span class='si-s'>"+esc(it.sub)+"</span>"):"")+"</div>";}).join('');
  box.hidden=false;}
function choose(i){var it=items[i]; if(!it)return; var b=bounds(),v=inp.value;
  var op=/:$/.test(it.value); var ins=it.value+(op?'':' ');
  inp.value=v.slice(0,b[0])+ins+v.slice(b[1]); var p=b[0]+ins.length; inp.setSelectionRange(p,p);
  close(); inp.focus(); update();}
function statics(list,partial){var p=partial.toLowerCase();
  items=list.filter(function(x){return !p||x[0].toLowerCase().indexOf(p)===0||x[1].toLowerCase().indexOf(p)>=0;})
    .map(function(x){return {value:x[1],label:x[0],sub:x[2],glyph:'⌕'};});
  sel=items.length?0:-1; render();}
async function people(kind,partial){var my=++seq;
  try{var r=await fetch(base+'/suggest?f='+kind+'&q='+encodeURIComponent(partial));
    if(!r.ok||my!==seq)return; var d=await r.json();
    items=(d.items||[]).map(function(it){return {value:it.value,label:it.label,sub:it.sub,icon:it.icon,
      glyph:(kind==='in'?'#':'@')};});
    sel=items.length?0:-1; render();}catch(e){}}
function update(){var tok=token(); var m=/^([a-zA-Z]+):(.*)$/.exec(tok);
  if(m){var key=m[1].toLowerCase(), val=m[2].replace(/^"/,'').replace(/^[@#]/,'');
    if(key==='from'||key==='mentions'||key==='in'){clearTimeout(timer);
      timer=setTimeout(function(){people(key,val);},110); return;}
    if(key==='has'){statics(HAS.map(function(k){return ['has:'+k,'has:'+k,''];}),val); return;}
    if(key==='before'||key==='after'||key==='on'){
      items=[{value:tok,label:(tok||key+':'),sub:'type a date — YYYY-MM-DD',glyph:'📅'}]; sel=0; render(); return;}
    close(); return;}
  if(tok.length===0 && inp.value.trim().length){close(); return;}
  statics(FILTERS,tok);}
inp.addEventListener('input',update);
inp.addEventListener('focus',update);
inp.addEventListener('keydown',function(e){ if(box.hidden||!items.length)return;
  if(e.key==='ArrowDown'){e.preventDefault();sel=(sel+1)%items.length;render();}
  else if(e.key==='ArrowUp'){e.preventDefault();sel=(sel-1+items.length)%items.length;render();}
  else if(e.key==='Enter'&&sel>=0){e.preventDefault();choose(sel);}
  else if(e.key==='Tab'&&sel>=0){e.preventDefault();choose(sel);}
  else if(e.key==='Escape'){e.preventDefault();close();}});
box.addEventListener('mousedown',function(e){var d=e.target.closest('.si');if(d){e.preventDefault();choose(+d.dataset.i);}});
document.addEventListener('click',function(e){if(!f.contains(e.target))close();});
})();
"""

# Shared by the channel and DM views: timestamps (and Discord <t:…> stamps), day separators, spoilers, the hover
# actions on each message (reply as SYKE, copy text, copy ID) and a stand-in for avatars that no longer load.
CHAT_JS = (
    "function fmt(s){var d=new Date(s*1000),n=new Date(),"
    "t=d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}),"
    "y=new Date(n.getTime()-864e5);"
    "if(d.toDateString()===n.toDateString())return'Today at '+t;"
    "if(d.toDateString()===y.toDateString())return'Yesterday at '+t;"
    "return d.toLocaleDateString()+' '+t;}"
    "function rel(d){var s=(d-Date.now())/1000,a=Math.abs(s),u=[[60,'second'],[3600,'minute'],[86400,'hour'],"
    "[2592000,'day'],[31536000,'month'],[1/0,'year']],p=1;"
    "for(var i=0;i<u.length;i++){if(a<u[i][0]){var r=new Intl.RelativeTimeFormat([],{numeric:'auto'});"
    "return r.format(Math.round(s/p),u[i][1]);}p=u[i][0];}}"
    "function dts(e){var d=new Date(+e.dataset.dts*1000),f=e.dataset.f,o={"
    "t:{hour:'2-digit',minute:'2-digit'},T:{hour:'2-digit',minute:'2-digit',second:'2-digit'},"
    "d:{day:'2-digit',month:'2-digit',year:'numeric'},D:{day:'numeric',month:'long',year:'numeric'},"
    "f:{day:'numeric',month:'long',year:'numeric',hour:'2-digit',minute:'2-digit'},"
    "F:{weekday:'long',day:'numeric',month:'long',year:'numeric',hour:'2-digit',minute:'2-digit'}};"
    "if(isNaN(d))return;e.textContent=f==='R'?rel(d):d.toLocaleString([],o[f]||o.f);e.title=d.toLocaleString();}"
    "function seps(){var p=document.getElementById('messages');if(!p)return;"
    "p.querySelectorAll('.daysep').forEach(function(x){x.remove();});var last=null;"
    "p.querySelectorAll('.m[data-mid]').forEach(function(m){if(m.parentNode!==p)return;"
    "var t=m.querySelector('time[data-ts]');if(!t)return;var d=new Date(+t.dataset.ts*1000),k=d.toDateString();"
    "if(k!==last){if(last!==null||m.previousElementSibling){var s=document.createElement('div');s.className='daysep';"
    "s.textContent=d.toLocaleDateString([],{day:'numeric',month:'long',year:'numeric'});m.before(s);}last=k;}});}"
    "function stamp(r){r.querySelectorAll('time[data-ts]').forEach(function(e){var t=+e.dataset.ts;"
    "e.textContent=e.classList.contains('gts')?new Date(t*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}):fmt(t);"
    "e.title=new Date(t*1000).toLocaleString();});r.querySelectorAll('time.dts').forEach(dts);seps();}"
    "function toast(t){var x=document.createElement('div');x.className='toast';x.textContent=t;"
    "document.body.appendChild(x);setTimeout(function(){x.remove();},1400);}"
    "function copy(t,what){if(navigator.clipboard)navigator.clipboard.writeText(t).then(function(){toast(what+' copied');},"
    "function(){toast(\"Couldn't copy\");});}"
    "document.addEventListener('click',function(e){var sp=e.target.closest('.spoiler');"
    "if(sp&&!sp.classList.contains('shown')){sp.classList.add('shown');e.preventDefault();return;}"
    "var b=e.target.closest('.acts button');if(!b)return;var m=b.closest('.m'),a=b.dataset.act;"
    "if(a==='id')copy(m.dataset.mid,'Message ID');"
    "else if(a==='copy'){var t=m.querySelector('.content > .text');copy(t?t.innerText.replace(/ ?\\(edited\\)$/,''):'','Text');}"
    "else if(a==='reply'){var f=document.getElementById('sayform');if(!f)return;"
    "f.querySelector('[name=reply_to]').value=m.dataset.mid;var rb=document.getElementById('replybar');"
    "rb.hidden=false;rb.querySelector('b').textContent=b.parentNode.dataset.name;f.querySelector('textarea').focus();}});"
    "document.addEventListener('error',function(e){var t=e.target;if(t.tagName==='IMG'&&!t.dataset.fb&&"
    "t.closest('.av,.rav,.mrow,.dmhead,.dmcard')){t.dataset.fb=1;t.src='https://cdn.discordapp.com/embed/avatars/0.png';}},true);"
    # Search box: a Discord-style autocomplete. Typing offers filters; from:/mentions: suggest people (with
    # avatars) and in: suggests channels, inserted as tokens that never break on spaces. The ⚙ chip menu stays
    # as a fallback.
    + SEARCH_JS
)


# The DM view: scroll up for older messages, new ones arrive every few seconds, and a jump-to-present pill.
DM_JS = (
    "var pane=document.getElementById('messages'),jb=document.getElementById('jumpnow'),unseen=0,loading=false,"
    "noMore=false;stamp(document);pane.scrollTop=pane.scrollHeight;"
    "function far(){return pane.scrollHeight-pane.scrollTop-pane.clientHeight;}"
    "function label(){jb.textContent=unseen?unseen+' new message'+(unseen>1?'s':'')+' · Jump to present':'Jump to present';}"
    "jb.onclick=function(){pane.scrollTop=pane.scrollHeight;unseen=0;jb.hidden=true;};"
    "async function older(){if(loading||noMore)return;var f=pane.querySelector('.m[data-mid]');if(!f)return;"
    "loading=true;try{var r=await fetch(location.pathname+'/messages?before='+f.dataset.mid);"
    "if(r.ok){var h=await r.text();if(h.indexOf('data-mid')===-1)noMore=true;else{var b=pane.scrollHeight;"
    "f.insertAdjacentHTML('beforebegin',h);stamp(pane);pane.scrollTop+=pane.scrollHeight-b;}}}catch(e){}loading=false;}"
    "pane.addEventListener('scroll',function(){if(pane.scrollTop<150)older();"
    "if(far()<100){unseen=0;jb.hidden=true;}else if(far()>600){label();jb.hidden=false;}});"
    "setInterval(async function(){if(document.hidden)return;var all=pane.querySelectorAll('.m[data-mid]');"
    "if(!all.length)return;var at=far()<100;"
    "try{var r=await fetch(location.pathname+'/messages?after='+all[all.length-1].dataset.mid);if(!r.ok)return;"
    "var t=document.createElement('div');t.innerHTML=await r.text();var n=0;"
    "Array.from(t.children).forEach(function(x){if(x.dataset&&x.dataset.mid&&"
    "!pane.querySelector(\".m[data-mid='\"+x.dataset.mid+\"']\")){pane.appendChild(x);n++;}});"
    "if(!n)return;var e=pane.querySelector('.dc-empty');if(e)e.remove();stamp(pane);"
    "if(at)pane.scrollTop=pane.scrollHeight;else{unseen+=n;label();jb.hidden=false;}}catch(e){}},5000);"
)


STRIP_CSS = (
    "<style>"
    ".statrow{display:flex;flex-wrap:wrap;gap:10px;margin:14px 0 6px;}"
    ".stat{flex:1 1 120px;background:var(--panel);border:1px solid var(--line);border-radius:12px;"
    "padding:12px 14px;}"
    ".statn{font-size:18px;font-weight:800;color:var(--text);}"
    ".statl{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;margin-top:2px;}"
    ".richlist{display:flex;flex-direction:column;gap:6px;margin-top:8px;}"
    ".richrow{display:grid;grid-template-columns:34px 32px 1fr auto;grid-template-rows:auto auto;"
    "align-items:center;gap:2px 10px;padding:8px 12px;border:1px solid var(--line);border-radius:10px;"
    "background:var(--panel);text-decoration:none;color:var(--text);}"
    ".richrow:hover{border-color:var(--brand);}"
    ".richrow .rank{grid-row:1/3;font-weight:800;color:var(--brand);text-align:center;}"
    ".richrow img{grid-row:1/3;width:32px;height:32px;border-radius:50%;}"
    ".richrow .rname{font-weight:600;}"
    ".richrow .rnet{font-weight:800;}"
    ".richrow .rsub{grid-column:3/5;font-size:11px;color:var(--muted);}"
    ".ei{width:1.15em;height:1.15em;vertical-align:-.22em;}"
    ".tier{font-size:10px;font-weight:700;letter-spacing:.06em;color:var(--brand);margin-left:6px;}"
    "</style>"
)


def esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""))


def _role_pos(member) -> int:
    return getattr(getattr(member, "top_role", None), "position", 0) or 0


_TOKEN = re.compile(r"<a?:\w{2,32}:\d+>|<@!?\d+>|<#\d+>|<@&\d+>|@everyone|@here")
_EMOJI = re.compile(r"<(a)?:(\w{2,32}):(\d+)>")


def render_emoji(text: str, guild, names: dict | None = None) -> str:
    """Escape a short string (an embed title/footer) but turn custom emoji and mentions into images/chips."""
    if not text:
        return ""
    names = names or {}
    out, last = [], 0
    for mo in _TOKEN.finditer(text):
        out.append(esc(text[last:mo.start()]))
        out.append(_token_html(mo.group(0), guild, names))
        last = mo.end()
    out.append(esc(text[last:]))
    return "".join(out)


def _token_html(token: str, guild, names: dict) -> str:
    em = _EMOJI.match(token)
    if em:
        ext = "gif" if em.group(1) else "png"
        name = em.group(2)
        return (f"<img class='ie' src='https://cdn.discordapp.com/emojis/{em.group(3)}.{ext}' "
                f"alt=':{esc(name)}:' title=':{esc(name)}:' loading='lazy'>")
    if token in ("@everyone", "@here"):
        return f"<span class='mention'>{token}</span>"
    user = re.match(r"<@!?(\d+)>", token)
    if user:
        uid = int(user.group(1))
        member = guild.get_member(uid) if guild is not None and hasattr(guild, "get_member") else None
        # The message payload carries mentioned users' names even without the Members intent.
        name = names.get(("u", uid)) or getattr(member, "display_name", None) or uid
        return f"<span class='mention'>@{esc(name)}</span>"
    chan = re.match(r"<#(\d+)>", token)
    if chan:
        cid = int(chan.group(1))
        ch = guild.get_channel(cid) if guild is not None and hasattr(guild, "get_channel") else None
        return f"<span class='mention'>#{esc(names.get(('c', cid)) or getattr(ch, 'name', None) or cid)}</span>"
    role = re.match(r"<@&(\d+)>", token)
    if role:
        rid = int(role.group(1))
        r = guild.get_role(rid) if guild is not None and hasattr(guild, "get_role") else None
        return f"<span class='mention'>@{esc(names.get(('r', rid)) or getattr(r, 'name', None) or rid)}</span>"
    return esc(token)


_CODE_BLOCK = re.compile(r"```(?:([\w+#.-]{1,20})\n)?(.*?)```", re.DOTALL)
_INLINE_CODE = re.compile(r"(`{1,2})([^`]|[^`].*?[^`])\1", re.DOTALL)
_DTS = re.compile(r"<t:(-?\d{1,13})(?::([tTdDfFR]))?>")
_MASKED = re.compile(r"\[([^\[\]\n]{1,200})\]\(<?(https?://[^\s)<>]+)>?\)")
_URL = re.compile(r"<(https?://[^\s>]+)>|https?://[^\s<]+[^\s<.,:;\"')\]!?*_~|]")
# A bare link to a media file (Discord CDN, Tenor, rule34, anywhere). The query string is kept because signed
# Discord CDN links need it. Used to preview media that was pasted as a link, the way Discord does.
_MEDIA_URL = re.compile(
    r"https?://[^\s<>|]+?\.(gif|gifv|png|jpe?g|webp|avif|bmp|mp4|webm|mov|m4v)(\?[^\s<>|]*)?", re.IGNORECASE)
_VIDEO_EXT = {"mp4", "webm", "mov", "m4v"}
_ATOM = re.compile("|".join(f"(?:{p.pattern})" for p in (_DTS, _TOKEN, _MASKED, _URL)))
_EMPHASIS = (
    (re.compile(r"\|\|(.+?)\|\|", re.DOTALL), "<span class='spoiler' title='Spoiler: click to show'>{}</span>"),
    (re.compile(r"\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*", re.DOTALL), "<strong><em>{}</em></strong>"),
    (re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*", re.DOTALL), "<strong>{}</strong>"),
    (re.compile(r"__(?!\s)(.+?)(?<!\s)__", re.DOTALL), "<u>{}</u>"),
    (re.compile(r"(?<![*\w])\*(?![\s*])(.+?)(?<![\s*])\*(?![*\w])", re.DOTALL), "<em>{}</em>"),
    (re.compile(r"(?<![\w_])_(?![\s_])(.+?)(?<![\s_])_(?![\w_])", re.DOTALL), "<em>{}</em>"),
    (re.compile(r"~~(?!\s)(.+?)(?<!\s)~~", re.DOTALL), "<s>{}</s>"),
)
_HOLD = re.compile("\x00(\\d+)\x00")


def _link(url: str, text: str | None = None) -> str:
    shown = esc(text) if text is not None else esc(url)
    return f"<a class='lnk' href='{esc(url)}' target='_blank' rel='noopener noreferrer nofollow'>{shown}</a>"


def _inline(text: str, guild, names: dict, held: list) -> str:
    """Mentions, emoji, timestamps and links, then **bold** / *italic* / __underline__ / ~~strike~~ / ||spoiler||."""
    out, last = [], 0
    for mo in _ATOM.finditer(text):
        out.append(esc(text[last:mo.start()]))
        tok = mo.group(0)
        dts, masked = _DTS.fullmatch(tok), _MASKED.fullmatch(tok)
        if dts:
            html_ = (f"<time class='dts' data-dts='{dts.group(1)}' data-f='{dts.group(2) or 'f'}'>"
                     f"{esc(tok)}</time>")
        elif masked:
            html_ = _link(masked.group(2), masked.group(1))
        elif tok.startswith("http") or tok.startswith("<http"):
            html_ = _link(tok.strip("<>"))
        else:
            html_ = _token_html(tok, guild, names)
        held.append(html_)
        out.append(f"\x00{len(held) - 1}\x00")
        last = mo.end()
    out.append(esc(text[last:]))
    rendered = "".join(out)
    for pattern, wrap in _EMPHASIS:
        rendered = pattern.sub(lambda m, w=wrap: w.format(m.group(1)), rendered)
    return rendered


def _blocks(text: str, guild, names: dict, held: list) -> str:
    """Line-level markdown: > quotes (and >>> for the rest), # headings, -# subtext and - lists."""
    lines = text.split("\n")
    out: list[str] = []
    quote: list[str] = []
    rest_quoted = False

    def flush():
        if quote:
            out.append("<div class='bq'>" + "\n".join(quote) + "</div>")
            quote.clear()

    for i, line in enumerate(lines):
        if rest_quoted:
            quote.append(_inline(line, guild, names, held))
            continue
        if line.startswith(">>> "):
            rest_quoted = True
            quote.append(_inline(line[4:], guild, names, held))
            continue
        if line.startswith("> ") or line == ">":
            quote.append(_inline(line[2:], guild, names, held))
            continue
        flush()
        heading = re.match(r"(#{1,3}) (\S.*)", line)
        if heading:
            out.append(f"<div class='h{len(heading.group(1))}'>{_inline(heading.group(2), guild, names, held)}</div>")
        elif line.startswith("-# ") and line[3:].strip():
            out.append(f"<div class='subtext'>{_inline(line[3:], guild, names, held)}</div>")
        elif re.match(r"\s{0,3}[-*] \S", line):
            depth = len(line) - len(line.lstrip())
            out.append(f"<div class='li' style='margin-left:{8 + depth * 8}px'>"
                       f"{_inline(line.lstrip()[2:], guild, names, held)}</div>")
        else:
            solo = _HOLD.fullmatch(line.strip())
            block = solo is not None and held[int(solo.group(1))].startswith("<pre")
            out.append(_inline(line, guild, names, held) + ("\n" if i < len(lines) - 1 and not block else ""))
    flush()
    return "".join(out)


def render_content(content: str, guild, names: dict | None = None, inline: bool = False) -> str:
    """Message text as Discord shows it: markdown, code, spoilers, links, timestamps, custom emoji as images and
    mentions as chips. Everything is escaped first; only the markup made here is HTML.

    `names` maps ('u'|'c'|'r', id) -> display name, built from the message's own mention lists so usernames resolve
    even when SYKE doesn't have the Server Members intent. `inline` is for one-line previews (reply snippets): no
    quotes, headings or code blocks.
    """
    if not content:
        return ""
    names = names or {}
    held: list[str] = []

    def code_block(mo):
        if inline:
            held.append(f"<code class='ic'>{esc(' '.join(mo.group(2).split()))}</code>")
        else:
            lang = f" data-lang='{esc(mo.group(1))}'" if mo.group(1) else ""
            held.append(f"<pre class='cb'{lang}><code>{esc(mo.group(2).strip(chr(10)))}</code></pre>")
        return f"\x00{len(held) - 1}\x00"

    def inline_code(mo):
        held.append(f"<code class='ic'>{esc(mo.group(2))}</code>")
        return f"\x00{len(held) - 1}\x00"

    text = _CODE_BLOCK.sub(code_block, content)
    text = _INLINE_CODE.sub(inline_code, text)
    if inline:
        rendered = _inline(" ".join(text.split()), guild, names, held)
    else:
        rendered = _blocks(text, guild, names, held)
    for _ in range(3):              # held pieces can hold others (a link inside a quote inside a spoiler)
        if "\x00" not in rendered:
            break
        rendered = _HOLD.sub(lambda m: held[int(m.group(1))], rendered)
    return rendered


def _mention_names(message) -> dict:
    """Resolve names for everyone the message mentions, from the payload (no Members intent needed)."""
    names: dict = {}
    for u in getattr(message, "mentions", []) or []:
        names[("u", u.id)] = getattr(u, "display_name", None) or getattr(u, "name", None) or u.id
    for c in getattr(message, "channel_mentions", []) or []:
        names[("c", c.id)] = getattr(c, "name", None) or c.id
    for r in getattr(message, "role_mentions", []) or []:
        names[("r", r.id)] = getattr(r, "name", None) or r.id
    return names


def base_url(request: web.Request, settings) -> str:
    if settings.web_base_url:
        return settings.web_base_url
    proto = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.headers.get("X-Forwarded-Host") or request.host
    return f"{proto}://{host}"


ANNOUNCE_TITLE = "✨ What's new in SYKE"
# Public-facing features only — never mention the owner dashboard or owner-only tools.
ANNOUNCE_BODY = (
    "**🛡️ Full moderation suite** — timeouts, warns, kicks, bans, tempban & softban, "
    "purge, slowmode, lock, and server-wide `!restrict`.\n"
    "**🚦 Automod** — word/slur filter, invite & link control, and anti-spam.\n"
    "**🚨 Server security** — anti-nuke and anti-raid protection.\n"
    "**🎉 Community** — weekly awards, `!guess`, custom welcome messages, and `!verify` gating.\n"
    "**🤖 Talk to SYKE** — @mention it anywhere and it replies in the server's own voice.\n"
    "**🧠 Profiles & vibes** — `!profile`, `!iq`, `!aura`, `!ship`, `!top`.\n"
    "**😀 Emojis & stickers** — `!emoji`, `!sticker`, `!steal`.\n"
    "**🔤 Text toys** — `!drunk`, `!scramble`, `!zalgo`, `!uwu`, `!mock`, `!keysmash`.\n"
    "Run `!help` to see everything."
)

BADGE_LABELS = {
    "staff": "Discord Staff", "partner": "Partner", "hypesquad": "HypeSquad Events",
    "bug_hunter": "Bug Hunter", "bug_hunter_level_2": "Bug Hunter Gold",
    "hypesquad_bravery": "HypeSquad Bravery", "hypesquad_brilliance": "HypeSquad Brilliance",
    "hypesquad_balance": "HypeSquad Balance", "early_supporter": "Early Supporter",
    "verified_bot": "Verified Bot", "early_verified_bot_developer": "Early Verified Bot Dev",
    "verified_bot_developer": "Early Verified Bot Dev", "discord_certified_moderator": "Certified Mod",
    "active_developer": "Active Developer", "system": "System", "team_user": "Team User",
    "spammer": "⚠ Flagged: likely spammer", "bot_http_interactions": "HTTP-only Bot",
}

# Guild permissions worth surfacing on a profile, strongest first.
KEY_PERMS = [
    ("administrator", "Administrator"), ("manage_guild", "Manage Server"),
    ("manage_roles", "Manage Roles"), ("manage_channels", "Manage Channels"),
    ("ban_members", "Ban"), ("kick_members", "Kick"), ("manage_messages", "Manage Messages"),
    ("moderate_members", "Timeout"), ("manage_webhooks", "Manage Webhooks"),
    ("mention_everyone", "Mention Everyone"), ("manage_emojis_and_stickers", "Manage Expressions"),
]


def rough_age(dt, now: datetime | None = None) -> str:
    """A compact human age like '3y 2mo' or '5 days' for a datetime."""
    if dt is None:
        return "—"
    now = now or datetime.now(timezone.utc)
    days = max((now - dt).days, 0)
    if days < 1:
        return "today"
    if days < 31:
        return f"{days} day{'s' if days != 1 else ''}"
    if days < 365:
        mo = days // 30
        return f"{mo} month{'s' if mo != 1 else ''}"
    yrs, rem = days // 365, (days % 365) // 30
    return f"{yrs}y" + (f" {rem}mo" if rem else "")


def hour_histogram(times, tz) -> list[int]:
    """Count a member's messages into 24 local-hour buckets."""
    hours = [0] * 24
    for t in times:
        try:
            hours[datetime.fromtimestamp(t, tz).hour] += 1
        except (ValueError, OSError, OverflowError):
            continue
    return hours


def peak_window(hours: list[int]) -> tuple[int, int] | None:
    """The busiest 3-hour window (start, end) given an hourly histogram, or None if silent."""
    if not any(hours):
        return None
    best_start, best_sum = 0, -1
    for start in range(24):
        total = sum(hours[(start + i) % 24] for i in range(3))
        if total > best_sum:
            best_start, best_sum = start, total
    return best_start, (best_start + 3) % 24


def join_clusters(joins, window: float = 60, min_size: int = 3) -> list[list[int]]:
    """Group user ids whose joins fall within `window` seconds of each other (raid-join bursts)."""
    timed = sorted(((j[5], j[0]) for j in joins if j[5] is not None), key=lambda x: x[0])
    clusters: list[list[int]] = []
    current: list[int] = []
    last = None
    for ts, uid in timed:
        if last is not None and ts - last <= window:
            current.append(uid)
        else:
            if len(current) >= min_size:
                clusters.append(current)
            current = [uid]
        last = ts
    if len(current) >= min_size:
        clusters.append(current)
    return clusters


SEARCH_SCAN = 1000
SEARCH_CHANNELS = 20      # most channels a single live (has:/pinned:/date) scan will walk
SEARCH_CAP = 300         # most rows a search collects before paging
SEARCH_PAGE = 25         # results per page, like Discord
HAS_KINDS = {"image", "video", "audio", "file", "link", "url", "embed", "sticker", "gif"}
_URL_IN = re.compile(r"https?://", re.IGNORECASE)
_MENTION_ID = re.compile(r"<@!?(\d+)>$")
_BARE_ID = re.compile(r"(\d{15,25})$")


class SearchFilters:
    """A parsed dashboard query: free text plus Discord-style from:/has:/mentions:/in:/pinned:/before:/after:/on:."""
    __slots__ = ("text", "terms", "from_ids", "from_names", "has", "before", "after",
                 "mention_ids", "mention_names", "in_ids", "in_names", "pinned")

    def __init__(self):
        self.text = ""
        self.terms: list[str] = []          # words/phrases that must all appear (AND), like Discord
        self.from_ids: set[int] = set()
        self.from_names: list[str] = []
        self.has: set[str] = set()
        self.before: float | None = None
        self.after: float | None = None
        self.mention_ids: set[int] = set()
        self.mention_names: list[str] = []
        self.in_ids: set[int] = set()
        self.in_names: list[str] = []
        self.pinned: bool | None = None

    @property
    def structural(self) -> bool:
        """Filters the stored corpus can't answer, so a live scan is needed. Dates and mentions are NOT here:
        `created_at` is stored and mentions live in the raw text, so the DB serves them. Only attachment kinds
        (`has:`) and pin state (`pinned:`) aren't stored, so those still need a live scan."""
        return bool(self.has or self.pinned is not None)

    @property
    def empty(self) -> bool:
        return not (self.terms or self.has_from or self.has_in or self.structural
                    or self.mention_ids or self.mention_names
                    or self.before is not None or self.after is not None)

    @property
    def has_from(self) -> bool:
        return bool(self.from_ids or self.from_names)

    @property
    def has_in(self) -> bool:
        return bool(self.in_ids or self.in_names)


def _parse_date(s: str) -> float | None:
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    return None


# A token is: a filter with a quoted value (from:"Ada Lovelace"), a filter with a bare value (from:ada),
# a bare quoted phrase ("exact words"), or a plain word. Quoted values keep names with spaces in one token,
# which is how the autocomplete inserts them — so a filter never breaks apart on a space, like Discord.
_TOKENISE = re.compile(r'[A-Za-z]+:"[^"]*"|"[^"]*"|\S+')
_FILTER_TOK = re.compile(r'([A-Za-z]+):(?:"([^"]*)"|(\S*))$')


def parse_search(query: str) -> SearchFilters:
    """Parse `from:@u has:image pinned:true before:2025-01-01 "exact phrase" words` into a SearchFilters.

    Bare words are AND terms (all must appear); "quoted text" is one phrase term, both like Discord. A filter
    value may be quoted (`from:"Ada Lovelace"`) so display names with spaces stay in one token.
    """
    f = SearchFilters()
    words = []
    for tok in _TOKENISE.findall(query or ""):
        if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':   # a quoted phrase is one literal term
            phrase = tok[1:-1].strip()
            if phrase:
                f.terms.append(phrase)
                words.append(phrase)
            continue
        fm = _FILTER_TOK.match(tok)
        key = (fm.group(1).lower() if fm else "")
        val = ((fm.group(2) if fm.group(2) is not None else fm.group(3)) if fm else "")
        if key in ("from", "mentions") and val:
            m = _MENTION_ID.match(val) or _BARE_ID.match(val)
            ids, names = ((f.from_ids, f.from_names) if key == "from" else (f.mention_ids, f.mention_names))
            if m:
                ids.add(int(m.group(1)))
            else:
                names.append(val.lstrip("@").lower())
        elif key == "has" and val.lower() in HAS_KINDS:
            f.has.add(val.lower())
        elif key == "in" and val:
            m = re.match(r"<#(\d+)>$", val) or _BARE_ID.match(val)
            if m:
                f.in_ids.add(int(m.group(1)))
            else:
                f.in_names.append(val.lstrip("#").lower())
        elif key == "before" and val:
            f.before = _parse_date(val) or f.before
        elif key == "after" and val:
            f.after = _parse_date(val) or f.after
        elif key == "on" and val:
            day = _parse_date(val)
            if day is not None:
                f.after, f.before = day, day + 86400      # that calendar day, midnight to midnight (UTC)
        elif key == "pinned" and val:
            v = val.lower()
            if v in ("true", "yes", "1"):
                f.pinned = True
            elif v in ("false", "no", "0"):
                f.pinned = False
        else:
            words.append(tok)
            f.terms.append(tok)
    f.text = " ".join(words)
    return f


def _filter_value(kind: str, aid: int) -> str:
    """The token the autocomplete inserts for a chosen person — the mention form, so it's unambiguous and
    needs no member-cache lookup to resolve (the results header prettifies it back to @name)."""
    return f"{kind}:<@{aid}>"


def _msg_has(m, kind: str) -> bool:
    atts = getattr(m, "attachments", []) or []
    embeds = getattr(m, "embeds", []) or []
    content = getattr(m, "content", "") or ""

    def ct(a):
        return (getattr(a, "content_type", None) or "").lower()

    comps = getattr(m, "components", []) or []
    if kind == "image":
        return (any(ct(a).startswith("image") for a in atts)
                or any(getattr(getattr(e, "image", None), "url", None)
                       or getattr(getattr(e, "thumbnail", None), "url", None) for e in embeds)
                or any(_ctype(c) in ("thumbnail", "media_gallery") for c in walk_components(comps)))
    if kind == "video":
        return (any(ct(a).startswith("video") for a in atts)
                or any(getattr(e, "type", "") == "gifv" or getattr(getattr(e, "video", None), "url", None)
                       for e in embeds))
    if kind == "audio":
        return any(ct(a).startswith("audio") for a in atts)
    if kind == "file":
        return bool(atts) or any(_ctype(c) == "file" for c in walk_components(comps))
    if kind == "embed":
        return bool(embeds) or any(_ctype(c) == "container" for c in comps)
    if kind == "sticker":
        return bool(getattr(m, "stickers", []) or [])
    if kind in ("link", "url"):
        return bool(_URL_IN.search(content)) or any(getattr(e, "url", None) for e in embeds)
    if kind == "gif":
        low = content.lower()
        return (".gif" in low or "tenor.com" in low or "giphy.com" in low
                or any(getattr(e, "type", "") == "gifv" for e in embeds))
    return False


def author_matches(aid: int, name: str, f: SearchFilters) -> bool:
    if aid in f.from_ids:
        return True
    low = (name or "").lower()
    return any(fn in low for fn in f.from_names)


def _ctype(c) -> str | None:
    t = getattr(c, "type", None)
    return getattr(t, "name", None) or (t if isinstance(t, str) else None)


def walk_components(components):
    """Yield every component in a Components-V2 tree (sections, containers, rows, accessories)."""
    for c in components or []:
        yield c
        yield from walk_components(getattr(c, "children", None) or [])
        acc = getattr(c, "accessory", None)
        if acc is not None:
            yield acc


def message_matches(m, f: SearchFilters) -> bool:
    """Does a (real or fake) message satisfy every filter in `f`?"""
    if f.has_from:
        name = getattr(m.author, "display_name", None) or getattr(m.author, "name", "")
        if not author_matches(getattr(m.author, "id", 0), name, f):
            return False
    if f.mention_ids or f.mention_names:
        hit = False
        for u in getattr(m, "mentions", []) or []:
            nm = (getattr(u, "display_name", None) or getattr(u, "name", "") or "").lower()
            if u.id in f.mention_ids or any(mn in nm for mn in f.mention_names):
                hit = True
                break
        if not hit:
            return False
    for kind in f.has:
        if not _msg_has(m, kind):
            return False
    if f.pinned is not None and bool(getattr(m, "pinned", False)) != f.pinned:
        return False
    created = getattr(m, "created_at", None)
    ts = created.timestamp() if created else None
    if f.before is not None and (ts is None or ts >= f.before):
        return False
    if f.after is not None and (ts is None or ts < f.after):
        return False
    if f.terms:
        hay = (getattr(m, "clean_content", None) or getattr(m, "content", "") or "").lower()
        if not all(t.lower() in hay for t in f.terms):      # every term must appear (AND), like Discord
            return False
    return True


# HTML

STYLE = """
:root{--bg:#100c09;--panel:#1e1710;--panel2:#2a2016;--line:#3e3122;--text:#f7f1e4;
--muted:#ab9b7e;--brand:#FFC738;--on-brand:#1a130b;--danger:#EF4444;--ok:#22C55E;--warn:#F59E0B;}
*{box-sizing:border-box;}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,Segoe UI,Roboto,sans-serif;}
a{color:var(--brand);text-decoration:none;}a:hover{text-decoration:underline;}
header{position:sticky;top:0;background:#17120c;border-bottom:1px solid var(--line);
padding:12px 20px;display:flex;align-items:center;gap:14px;z-index:5;}
header .brand{font-weight:700;color:var(--brand);font-size:17px;}
header .sp{flex:1;}
.wrap{max-width:1100px;margin:0 auto;padding:20px;}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:14px;}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;}
.card h3{margin:0 0 6px;font-size:16px;}
.muted{color:var(--muted);font-size:13px;}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}
.chip{background:var(--panel2);border:1px solid var(--line);border-radius:999px;
padding:2px 10px;font-size:12px;color:var(--muted);}
.chips{display:flex;flex-wrap:wrap;gap:6px;}
.chip.perm{color:#dbdee1;border-color:var(--brand);}
.note.warn{border-left-color:var(--warn);color:#f3c780;}
.heat{display:flex;align-items:flex-end;gap:3px;height:90px;margin-top:6px;}
.hb{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;gap:3px;}
.hb .hbf{width:100%;background:var(--brand);border-radius:3px 3px 0 0;min-height:3px;}
.hb span{font-size:9px;color:var(--muted);}
.altgrid{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;}
.altu{display:inline-flex;align-items:center;gap:6px;background:var(--panel2);border:1px solid var(--line);border-radius:999px;padding:2px 10px 2px 2px;font-size:13px;color:#d8cdb5;}
.altu:hover{color:#fff;text-decoration:none;border-color:var(--brand);}
.altu img{width:22px;height:22px;border-radius:50%;}
.altburst{margin:8px 0;padding:8px 10px;background:#17171d;border:1px solid var(--line);border-radius:8px;}
.ann-form{display:flex;flex-direction:column;gap:12px;margin:12px 0 20px;max-width:560px;}
.ann-form label{font-size:13px;color:var(--muted);font-weight:600;}
.ann-form select,.ann-form input,.ann-form textarea{width:100%;background:#1e1e26;border:1px solid var(--line);
border-radius:8px;color:var(--text);padding:9px 11px;font:inherit;font-size:15px;margin-top:4px;}
.ann-form textarea{resize:vertical;line-height:1.5;}
.dmgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:10px;margin-top:14px;}
.dmcard{display:flex;align-items:center;gap:10px;background:var(--panel2);border:1px solid var(--line);
border-radius:10px;padding:10px 12px;color:var(--text);}
.dmcard:hover{border-color:var(--brand);text-decoration:none;background:#2a2016;}
.dmcard img{width:40px;height:40px;border-radius:50%;flex:none;}
.dmav{width:40px;height:40px;border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center;
background:var(--panel);}
.dmn{font-weight:600;}
.dmhead{display:flex;align-items:center;gap:12px;padding:12px 18px;border-bottom:1px solid var(--line);background:#1e1710;}
.dmhead img{width:36px;height:36px;border-radius:50%;}
.dm-pane{height:calc(100vh - 56px - 61px);height:calc(100dvh - 56px - 61px);}
.btn{display:inline-block;background:var(--panel2);border:1px solid var(--line);color:var(--text);
border-radius:8px;padding:7px 12px;font-size:14px;cursor:pointer;}
.btn:hover{border-color:var(--brand);text-decoration:none;}
.btn.brand{background:var(--brand);border-color:var(--brand);color:var(--on-brand);}
.btn.danger{background:var(--danger);border-color:var(--danger);color:#fff;}
.btn.sm{padding:4px 9px;font-size:13px;}
input,select,textarea{background:var(--panel2);border:1px solid var(--line);color:var(--text);
border-radius:8px;padding:8px;font:inherit;width:100%;}
label{display:block;font-size:13px;color:var(--muted);margin:8px 0 3px;}
table{width:100%;border-collapse:collapse;}
td,th{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top;}
.msg{padding:8px 0;border-bottom:1px solid var(--line);}
.msg .who{font-weight:600;}.msg .when{color:var(--muted);font-size:12px;margin-left:6px;}
.msg .body{white-space:pre-wrap;word-break:break-word;margin-top:2px;}
.note{background:var(--panel2);border-left:3px solid var(--brand);padding:8px 12px;border-radius:6px;margin:10px 0;}
.note.err{border-color:var(--danger);}.note.ok{border-color:var(--ok);}
.cols{display:grid;grid-template-columns:260px 1fr;gap:18px;}
.list a{display:block;padding:6px 8px;border-radius:7px;color:var(--text);}
.list a:hover{background:var(--panel2);text-decoration:none;}
.list a.on{background:var(--panel2);color:var(--brand);}
form.inline{display:inline;}
h1{font-size:22px;margin:0 0 4px;}h2{font-size:17px;margin:22px 0 10px;}
@media(max-width:760px){.cols{grid-template-columns:1fr;}}
/* Discord-like channel view */
.dc{display:flex;height:calc(100vh - 56px);height:calc(100dvh - 56px);position:relative;}
.dc-burger{display:none;cursor:pointer;background:none;border:none;color:var(--text);font-size:22px;line-height:1;padding:0 6px 0 0;margin:0;}
.dc-backdrop{display:none;}
.dc-side{width:240px;flex:0 0 240px;background:#17171d;border-right:1px solid var(--line);overflow-y:auto;padding:8px 6px;}
.dc-side .srv{font-weight:700;padding:6px 8px;border-bottom:1px solid var(--line);margin-bottom:6px;display:block;color:var(--text);}
.dc-cat{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin:12px 8px 2px;font-weight:700;}
.dc-ch{display:block;padding:5px 8px;border-radius:6px;color:#b3a283;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:14px;}
.dc-ch:hover{background:#2a2016;color:var(--text);text-decoration:none;}
.dc-ch.on{background:#3e3122;color:#fff;}
.dc-ch.voice{color:#6e5b40;cursor:default;}
.dc-ch.voice:hover{background:none;color:#6e5b40;}
.dc-ch.vc{white-space:normal;overflow:visible;padding:5px 8px 2px;}
.vc-head{color:#b3a283;display:flex;align-items:center;gap:4px;}
.vc-count{margin-left:auto;font-size:11px;background:#3e3122;color:#b9bbbe;border-radius:8px;padding:0 6px;}
.vc-members{margin:2px 0 4px 14px;display:flex;flex-direction:column;gap:1px;}
.vc-m{display:flex;align-items:center;gap:6px;padding:3px 6px;border-radius:6px;color:#d8cdb5;font-size:13px;}
.vc-m:hover{background:#2a2016;color:#fff;text-decoration:none;}
.vc-m.dim{color:#7d6c52;}
.vc-av{width:20px;height:20px;border-radius:50%;flex:none;}
.vc-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.vb{flex:none;margin-left:auto;font-size:11px;line-height:1;}
.vb+.vb{margin-left:4px;}
.vb.mut,.vb.deaf{filter:grayscale(1);opacity:.85;}
.vb.live{background:#EF4444;color:#fff;font-weight:700;border-radius:4px;padding:1px 4px;font-size:9px;letter-spacing:.03em;}
.vb.cam{opacity:.9;}
.dc-main{flex:1;display:flex;flex-direction:column;min-width:0;}
.dc-head{padding:12px 16px;border-bottom:1px solid var(--line);font-weight:700;display:flex;gap:10px;align-items:center;background:#1e1710;}
.dc-head .hash{color:var(--muted);}
.dc-head .topic{font-weight:400;color:var(--muted);font-size:13px;border-left:1px solid var(--line);padding-left:10px;}
.dc-msgs{flex:1;overflow-y:auto;padding:14px 16px 20px;display:flex;flex-direction:column;}
.m{display:flex;gap:14px;padding:2px 8px;border-radius:4px;margin-top:14px;}
.m.grouped{margin-top:0;}
.m:hover{background:#1e1e26;}
.m .av{width:40px;flex:0 0 40px;}
.m .av img{width:40px;height:40px;border-radius:50%;display:block;}
.m.grouped .av{height:0;overflow:visible;}
.m.grouped .av img{display:none;}
.m{position:relative;}
.gts{display:block;visibility:hidden;font-size:10px;color:var(--muted);text-align:right;line-height:22px;white-space:nowrap;}
.m:hover .gts{visibility:visible;}
.m .acts{position:absolute;top:-14px;right:12px;display:none;gap:2px;background:#2a2016;border:1px solid var(--line);
border-radius:8px;padding:2px;box-shadow:0 4px 12px rgba(0,0,0,.35);z-index:2;}
.m:hover .acts,.m .acts:focus-within{display:flex;}
.m .acts button,.m .acts a{background:none;border:0;color:#b5bac1;width:28px;height:26px;border-radius:6px;
font-size:14px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;}
.m .acts button:hover,.m .acts a:hover{background:#3e3122;color:#fff;text-decoration:none;}
.no-reply .m .acts [data-act=reply]{display:none;}
.m .text strong{color:#f2f3f5;}
.m .text .lnk,.emb .lnk,.cv-text .lnk{color:#00a8fc;}
.ic{background:#2b2d31;border:1px solid #1f2023;border-radius:4px;padding:0 .25em;font-size:.86em;
font-family:ui-monospace,SFMono-Regular,Consolas,monospace;}
.cb{background:#2b2d31;border:1px solid #1f2023;border-radius:6px;padding:8px 10px;margin:4px 0;max-width:720px;
overflow-x:auto;white-space:pre;font-size:13px;line-height:1.45;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;}
.cb code{background:none;border:0;padding:0;}
.bq{border-left:4px solid #4e5058;padding-left:10px;margin:2px 0;}
.h1,.h2,.h3{font-weight:700;color:#f2f3f5;line-height:1.3;margin:6px 0 2px;}
.h1{font-size:1.5em;}.h2{font-size:1.25em;}.h3{font-size:1.1em;}
.subtext{font-size:12px;color:var(--muted);}
.li::before{content:'•';margin-right:8px;color:var(--muted);}
.spoiler{background:#1e1f22;color:transparent;border-radius:3px;cursor:pointer;transition:background .1s;}
.spoiler *{visibility:hidden;}
.spoiler.shown{background:#ffffff1a;color:inherit;cursor:auto;}
.spoiler.shown *{visibility:visible;}
.dts{background:#ffffff14;border-radius:3px;padding:0 2px;}
.dm-wrap{position:relative;}
.dmfind{width:100%;max-width:420px;margin:4px 0 12px;background:#100c09;border:1px solid var(--line);border-radius:8px;
color:var(--text);font-size:14px;padding:8px 10px;}
.dmflag{margin-left:6px;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:#f87171;
border:1px solid #f8717166;border-radius:4px;padding:0 4px;vertical-align:middle;}
.daysep{display:flex;align-items:center;gap:8px;margin:18px 8px 2px;color:var(--muted);font-size:12px;font-weight:600;}
.daysep::before,.daysep::after{content:'';flex:1;border-top:1px solid var(--line);}
.jumpwrap{position:relative;height:0;}
.jumpnow{position:absolute;left:50%;transform:translateX(-50%);bottom:12px;z-index:5;background:var(--brand);color:var(--on-brand);
border:0;border-radius:999px;padding:6px 14px;font-size:13px;font-weight:600;box-shadow:0 4px 14px rgba(0,0,0,.4);
cursor:pointer;}
.jumpnow[hidden]{display:none;}
.replybar{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--muted);background:#1e1e26;
border-radius:8px 8px 0 0;padding:6px 10px;margin-bottom:-4px;}
.replybar[hidden]{display:none;}
.replybar b{color:var(--text);}
.dc-head .topic{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;flex:0 1 auto;}
.ch-tabs a,#hidedel{white-space:nowrap;}
.replybar label{margin-left:auto;display:flex;gap:4px;align-items:center;cursor:pointer;}
.replybar .x{background:none;border:0;color:var(--muted);font-size:16px;cursor:pointer;}
.toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#111118;color:#fff;
border:1px solid var(--line);border-radius:8px;padding:6px 12px;font-size:13px;z-index:50;}
.m .content{min-width:0;flex:1;}
.m .head{display:flex;align-items:baseline;gap:8px;line-height:1.3;}
.m .name{font-weight:600;color:#f2f3f5;}
.m .name .app{background:var(--brand);color:var(--on-brand);font-size:9px;font-weight:700;border-radius:3px;padding:0 4px;margin-left:5px;vertical-align:middle;letter-spacing:.02em;}
.m .ts{font-size:11px;color:var(--muted);}
.m .text{white-space:pre-wrap;word-break:break-word;color:#dbdee1;}
.m .text.empty{color:var(--muted);font-style:italic;}
.m .reply{font-size:13px;color:var(--muted);margin-bottom:2px;display:flex;gap:4px;align-items:center;overflow:hidden;white-space:nowrap;}
.m .reply[data-jump]{cursor:pointer;}
.m .reply[data-jump]:hover .rt{color:#dbdee1;}
.m .reply[data-jump]:hover .rn{filter:brightness(1.2);}
.m .reply .ra{color:#4e5058;margin-right:2px;}
.m .reply .rav{width:16px;height:16px;border-radius:50%;flex:none;}
.m .reply .rn{color:#b9bbbe;font-weight:600;flex:none;}
.m .reply .rt{overflow:hidden;text-overflow:ellipsis;min-width:0;}
.m .reply .rt .ie{width:16px;height:16px;vertical-align:-3px;}
.m .reply .rmeta{font-style:italic;opacity:.8;}
.m.flash{animation:mflash 1.4s ease-out;border-radius:4px;}
@keyframes mflash{0%,30%{background:rgba(88,101,242,.28);}100%{background:transparent;}}
.att{display:block;margin-top:4px;}
.att img{max-width:420px;max-height:320px;border-radius:8px;display:block;}
.att-media{max-width:420px;max-height:320px;border-radius:8px;display:block;background:#000;}
.att-audio audio{width:360px;max-width:100%;margin-top:3px;}
.att-audio .fn{font-size:13px;color:#dbdee1;}
.att-file{display:flex;gap:10px;align-items:center;background:#2b2d31;border:1px solid var(--line);
border-radius:8px;padding:10px 12px;max-width:400px;color:var(--text);}
.att-file:hover{text-decoration:none;border-color:var(--brand);}
.att-file .fi{font-size:20px;}
.att-file .fn{font-size:13px;word-break:break-word;}
.emb{border-left:4px solid var(--brand);background:#2b2d31;border-radius:4px;padding:8px 12px;margin-top:4px;max-width:520px;display:flex;gap:10px;}
.emb .emb-main{min-width:0;flex:1;}
.emb .et{font-weight:600;margin:2px 0;display:block;color:#8ab4f8;}
.emb .ed{color:#dbdee1;font-size:14px;white-space:pre-wrap;word-break:break-word;}
.emb .emb-img{display:block;max-width:100%;max-height:300px;border-radius:6px;margin-top:8px;}
.emb .ea{display:flex;align-items:center;gap:6px;font-size:13px;font-weight:600;color:#dbdee1;margin-bottom:2px;}
.emb .ea-ic{width:20px;height:20px;border-radius:50%;}
.emb .efs{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:6px;}
.emb .ef{min-width:100%;}
.emb .ef.inline{min-width:30%;flex:1;}
.emb .efn{font-size:13px;font-weight:600;color:#fff;}
.emb .efv{font-size:13px;color:#d8cdb5;white-space:pre-wrap;word-break:break-word;}
.emb .eft{display:flex;align-items:center;gap:6px;font-size:11px;color:var(--muted);margin-top:8px;}
.emb .ef-ic{width:16px;height:16px;border-radius:50%;}
.emb .eth{width:72px;height:72px;border-radius:6px;object-fit:cover;flex:none;}
.cv-box{border-left:4px solid var(--brand);background:#2b2d31;border-radius:6px;padding:8px 12px;margin-top:4px;max-width:520px;}
.cv-text{color:#dbdee1;font-size:14px;white-space:pre-wrap;word-break:break-word;margin:2px 0;}
.cv-section{display:flex;gap:10px;align-items:flex-start;}
.cv-section .cv-main{flex:1;min-width:0;}
.cv-thumb img{width:80px;height:80px;border-radius:6px;object-fit:cover;}
.cv-gallery{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px;}
.cv-gallery img{max-width:160px;max-height:160px;border-radius:6px;}
.cv-sep{border:none;border-top:1px solid var(--line);margin:6px 0;}
.cv-btn{display:inline-block;margin:4px 4px 0 0;font-size:12px;background:#3a3c43;border:1px solid var(--line);border-radius:6px;padding:3px 10px;color:#dbdee1;}
.cv-btn:hover{border-color:var(--brand);text-decoration:none;}
.sr-ch{font-size:12px;color:var(--muted);margin-left:8px;}
.fwd{border-left:3px solid #4e5058;background:#2b2d3155;border-radius:4px;padding:4px 10px;margin-top:4px;max-width:520px;}
.fwd-tag{font-size:11px;color:var(--muted);font-style:italic;margin-bottom:2px;}
.rx{display:inline-flex;gap:5px;align-items:center;background:#2b2d31;border:1px solid var(--line);border-radius:8px;padding:1px 7px;font-size:12px;margin:5px 4px 0 0;color:#b9bbbe;}
button.rx.rxc{cursor:pointer;font-family:inherit;}
button.rx.rxc:hover{border-color:var(--brand);color:#fff;}
.rx-panel{margin:6px 0 2px;background:#17171d;border:1px solid var(--line);border-radius:8px;padding:8px 10px;max-width:460px;}
.rxp-empty{color:var(--muted);font-size:13px;}
.rxp-group{display:flex;gap:8px;align-items:flex-start;padding:4px 0;border-top:1px solid var(--line);}
.rxp-group:first-child{border-top:none;}
.rxp-emoji{display:flex;align-items:center;gap:3px;flex:none;color:#b9bbbe;font-size:13px;min-width:38px;}
.rxp-emoji .ie{width:18px;height:18px;}
.rxp-users{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;}
.rxp-u{display:inline-flex;align-items:center;gap:4px;color:#d8cdb5;font-size:12px;background:#2b2d31;border-radius:10px;padding:1px 8px 1px 2px;}
.rxp-u:hover{color:#fff;text-decoration:none;background:#363a44;}
.rxp-u img{width:18px;height:18px;border-radius:50%;}
.dc-input{padding:10px 16px 14px;border-top:1px solid var(--line);background:#1e1710;}
.dc-input textarea{width:100%;resize:vertical;background:#2b2d31;border-color:#2b2d31;}
.dc-input .ir{margin-top:6px;display:flex;justify-content:space-between;align-items:center;}
.dc-empty{color:var(--muted);text-align:center;margin-top:30px;}
.chsearch{width:calc(100% - 4px);margin:4px 2px 6px;padding:6px 8px;background:#100c09;border:1px solid var(--line);
border-radius:6px;color:var(--text);font-size:13px;}
.ch-tabs{display:flex;gap:4px;margin-left:auto;}
.ch-tabs a{font-size:13px;font-weight:600;color:var(--muted);padding:4px 10px;border-radius:6px;}
.ch-tabs a:hover{background:#2a2016;color:var(--text);text-decoration:none;}
.ch-tabs a.on{background:#3e3122;color:#fff;}
/* Masonry: full images at their own aspect ratio, nothing cropped — Discord-style. */
.media-grid{flex:1;overflow-y:auto;padding:14px 16px;columns:5 220px;column-gap:8px;}
.media-grid.mem{flex:none;overflow:visible;padding:0;margin-top:8px;columns:4 120px;}
@media(max-width:900px){.media-grid{columns:3 160px;}}
@media(max-width:560px){.media-grid{columns:2 140px;}}
.tile-wrap{position:relative;break-inside:avoid;margin:0 0 8px;}
.tile-wrap .tile{margin:0;}
.tile-wrap .rm{position:absolute;top:4px;right:4px;margin:0;z-index:2;}
.rmx{width:24px;height:24px;line-height:1;padding:0;border:0;border-radius:50%;cursor:pointer;
background:rgba(0,0,0,.65);color:#fff;font-size:13px;opacity:0;transition:opacity .12s;}
.tile-wrap:hover .rmx,.rmx:focus{opacity:1;}
.rmx:hover{background:#dc2626;}
.tile{position:relative;break-inside:avoid;margin:0 0 8px;border-radius:8px;overflow:hidden;
background:#17171d;display:block;min-height:60px;}
.tile img,.tile video,.tile canvas{width:100%;height:auto;display:block;background:#17171d;}
.tilejump{position:absolute;top:6px;right:6px;z-index:3;width:28px;height:28px;border-radius:7px;
display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.6);color:#fff;font-size:14px;
opacity:0;transition:opacity .12s;text-decoration:none;}
.tile:hover .tilejump{opacity:1;}
.tilejump:hover{background:var(--brand);color:var(--on-brand);text-decoration:none;}
.tile .cap{position:absolute;left:0;right:0;bottom:0;padding:14px 7px 5px;font-size:11px;color:#fff;display:flex;
align-items:center;gap:5px;background:linear-gradient(transparent,rgba(0,0,0,.85));white-space:nowrap;
overflow:hidden;text-overflow:ellipsis;}
.tile .capav{width:16px;height:16px;border-radius:50%;flex:none;}
.tile .gifbadge{position:absolute;top:6px;left:6px;font-size:10px;font-weight:700;letter-spacing:.04em;
background:rgba(0,0,0,.72);color:#fff;border-radius:4px;padding:1px 5px;pointer-events:none;z-index:2;}
.tile.gif:hover .gifbadge{background:var(--brand);}
.tile.gif canvas{min-height:120px;background:#17171d;}
.tile.gif canvas.painted{min-height:0;}
.tile .giflabel{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
text-align:center;padding:10px;font-size:12px;font-weight:600;color:#ddd2ba;background:#17171d;
text-transform:capitalize;word-break:break-word;}
.tile .play{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:30px;
color:#fff;text-shadow:0 1px 4px #000;pointer-events:none;}
.tile.file{aspect-ratio:auto;background:#2b2d31;padding:10px;color:var(--text);font-size:13px;}
.ch-search{margin-left:auto;display:flex;align-items:center;gap:8px;}
.srch-wrap{position:relative;display:flex;align-items:center;}
.ch-search input[name=q]{background:#100c09;border:1px solid var(--line);border-radius:6px;color:var(--text);
font-size:13px;padding:5px 30px 5px 8px;width:clamp(180px,24vw,340px);}
.srch-ops{position:absolute;right:2px;top:50%;transform:translateY(-50%);background:none;border:0;color:var(--muted);
cursor:pointer;font-size:14px;width:26px;height:26px;border-radius:5px;}
.srch-ops:hover{color:#fff;background:#2b2d31;}
.srch-menu{position:absolute;top:calc(100% + 6px);right:0;z-index:20;width:260px;background:#211a12;
border:1px solid var(--line);border-radius:10px;padding:10px;box-shadow:0 8px 24px rgba(0,0,0,.45);}
.srch-menu-t{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin-bottom:6px;}
.srch-chips{display:flex;flex-wrap:wrap;gap:5px;}
.srch-chips button{background:#2b2d31;border:1px solid var(--line);color:#dbdee1;border-radius:6px;padding:3px 7px;
font-size:12px;cursor:pointer;font-family:ui-monospace,Consolas,monospace;}
.srch-chips button:hover{background:var(--brand);border-color:var(--brand);color:var(--on-brand);}
.srch-here{font-size:12px;color:var(--muted);display:flex;align-items:center;gap:4px;white-space:nowrap;cursor:pointer;}
.srch-sugg{position:absolute;top:calc(100% + 4px);left:0;right:0;z-index:30;background:#211a12;border:1px solid var(--line);
border-radius:8px;box-shadow:0 10px 30px rgba(0,0,0,.45);padding:4px;max-height:300px;overflow:auto;}
.srch-sugg .si{display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:6px;cursor:pointer;color:#dbdee1;}
.srch-sugg .si.on,.srch-sugg .si:hover{background:var(--brand);color:var(--on-brand);}
.srch-sugg .si-av{width:22px;height:22px;border-radius:50%;object-fit:cover;flex:none;}
.srch-sugg .si-g{width:22px;height:22px;border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center;
background:#2b2d31;color:var(--muted);font-size:13px;}
.srch-sugg .si.on .si-g{background:rgba(255,255,255,.2);color:#fff;}
.srch-sugg .si-l{font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.srch-sugg .si-s{margin-left:auto;font-size:11px;color:var(--muted);white-space:nowrap;padding-left:8px;}
.srch-sugg .si.on .si-s{color:rgba(255,255,255,.75);}
.sr-head{color:var(--muted);font-size:13px;padding:4px 2px 10px;border-bottom:1px solid var(--line);margin-bottom:8px;
display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;}
.sr-sort{margin-left:auto;display:flex;gap:4px;align-items:center;}
.sr-sort a{padding:2px 8px;border-radius:5px;font-size:12px;color:var(--muted);}
.sr-sort a.on{background:#3e3122;color:#fff;}
.sr-clear{font-size:12px;}
.sr{padding:8px;border-radius:6px;margin-bottom:2px;}
.sr:hover{background:#1e1e26;}
.sr .head{display:flex;align-items:baseline;gap:8px;}
.sr .name{font-weight:600;color:#f2f3f5;}
.sr .sr-ch{font-weight:600;}
.sr .jump{margin-left:auto;font-size:12px;}
.sr .text{white-space:pre-wrap;word-break:break-word;color:#dbdee1;margin-top:2px;}
.sr-more{display:block;text-align:center;margin:12px auto;padding:8px;border:1px solid var(--line);
border-radius:8px;max-width:260px;font-size:13px;font-weight:600;}
.sr-more:hover{background:#1e1e26;text-decoration:none;}
mark{background:#f5b30155;color:#ffe08a;border-radius:2px;padding:0 1px;}
.m .name{text-decoration:none;}
.m .name:hover{text-decoration:underline;}
.m .av img{cursor:pointer;}
/* Member list (right column) */
.dc-members{width:240px;flex:0 0 240px;background:#17171d;border-left:1px solid var(--line);overflow-y:auto;padding:12px 8px;}
.dc-members .mcat{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);font-weight:700;margin:12px 8px 4px;}
.mrow{display:flex;gap:10px;align-items:center;padding:4px 8px;border-radius:6px;color:#d8cdb5;}
.mrow:hover{background:#2a2016;text-decoration:none;color:#fff;}
.mrow img{width:28px;height:28px;border-radius:50%;}
.mrow .mn{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:14px;}
.mrow .mbot{font-size:8px;background:var(--brand);color:var(--on-brand);border-radius:3px;padding:0 3px;margin-left:4px;}
@media(max-width:900px){.dc-members{display:none;}}
/* Phone layout: channel list becomes a slide-in drawer, media fits the screen. */
@media(max-width:820px){
  .dc-burger{display:inline-flex;align-items:center;}
  .dc-side{position:absolute;top:0;bottom:0;left:0;z-index:30;width:80%;max-width:300px;flex-basis:80%;
    transform:translateX(-100%);transition:transform .22s ease;box-shadow:6px 0 24px #000a;}
  .dc.show-side .dc-side{transform:translateX(0);}
  .dc.show-side .dc-backdrop{display:block;position:absolute;inset:0;z-index:20;background:#0008;}
  .dc-head{padding:10px 12px;flex-wrap:wrap;gap:8px;position:sticky;top:0;z-index:10;}
  .dc-head .topic{display:none;}
  .ch-search{order:3;flex:1 1 100%;}
  .srch-wrap{flex:1;}
  .ch-search input[name=q]{width:100%;font-size:16px;}
  .dc-msgs{padding:12px 10px 18px;}
  .m{gap:10px;padding:2px 2px;}
  .m .av,.m .av img{width:36px;flex-basis:36px;height:36px;}
  .att img,.att-media{max-width:100%;}
  .att-audio audio{width:100%;}
  .emb,.cv-box,.fwd,.rx-panel,.att-file{max-width:100%;}
  .cv-gallery img{max-width:46%;}
  .dc-input textarea{font-size:16px;}
  .prof{padding:18px 14px;}
  .prof-grid{grid-template-columns:repeat(auto-fit,minmax(130px,1fr));}
  .heat{height:70px;}
  .wrap{padding:14px;}
  header{padding:10px 14px;gap:10px;}
}
/* Live monitoring */
.dot-live{display:inline-block;width:9px;height:9px;border-radius:50%;background:#7d6c52;vertical-align:middle;}
.dot-live.on{background:var(--ok);box-shadow:0 0 0 3px #22c55e33;animation:beat 2s infinite;}
@keyframes beat{50%{box-shadow:0 0 0 6px #22c55e11;}}
.ch-tools{display:flex;align-items:center;gap:8px;margin-left:auto;}
.m.deleted{background:#ef44440f;border-left:2px solid var(--danger);}
.m.deleted .text{color:#c99;text-decoration:line-through;text-decoration-color:#ef444488;}
.delt{display:inline-block;font-size:11px;font-weight:600;color:var(--danger);text-transform:uppercase;letter-spacing:.3px;}
body.hide-deleted .m.deleted{display:none;}
.edited{font-size:11px;color:var(--muted);}
.hist{margin-top:4px;font-size:13px;color:var(--muted);}
.hist summary{cursor:pointer;font-size:12px;}
.hist .hv{border-left:2px solid var(--line);padding:2px 8px;margin:3px 0;white-space:pre-wrap;word-break:break-word;}
.rxs.empty{display:none;}
.rxs.pulse .rx{animation:pop .5s ease;}
@keyframes pop{40%{transform:scale(1.12);}}
.rx.me{border-color:var(--brand);}
.live{max-width:980px;margin:0 auto;}
.live-top{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-top:6px;}
.live-bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:10px 0 8px;}
.live-bar select{width:auto;max-width:260px;}
.live-bar input{flex:1 1 220px;width:auto;}
.live-kinds{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px;}
.live-kinds .chip{display:inline-flex;align-items:center;gap:5px;margin:0;cursor:pointer;user-select:none;font-size:13px;}
.live-kinds .chip input{width:auto;margin:0;accent-color:var(--brand);}
.feed{display:flex;flex-direction:column;gap:6px;}
.fi{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--line);border-radius:10px;
padding:8px 12px;min-width:0;}
.fi.new{animation:slide .35s ease;}
@keyframes slide{from{opacity:0;transform:translateY(-6px);}}
.fi.k-msg{border-left-color:var(--brand);}.fi.k-edit{border-left-color:var(--warn);}
.fi.k-del{border-left-color:var(--danger);}.fi.k-rx{border-left-color:#ec4899;}
.fi.k-join{border-left-color:var(--ok);}.fi.k-leave{border-left-color:#64748b;}.fi.k-voice{border-left-color:#06b6d4;}
.fh{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-bottom:4px;}
.fh .fk{font-weight:600;color:var(--text);}
.fh .fg{color:var(--muted);}.fh .fc{font-weight:600;}.live.scoped .fh .fg{display:none;}
.fh .ts{margin-left:auto;font-size:11px;}
.fq{display:flex;align-items:center;gap:6px;flex-wrap:wrap;word-break:break-word;font-size:14px;}
.fq.old{color:var(--muted);}
.fav{width:20px;height:20px;border-radius:50%;flex:none;}
.frx .ie{width:1.3em;height:1.3em;}
.fi .m{padding:2px 0;background:none;}
.fi .m .acts{display:none!important;}
.fi .m:hover{background:none;}
.fi .rx{pointer-events:none;}
/* Server overview */
.ov{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0;}
.ov .stat .v small{font-size:12px;color:var(--muted);font-weight:500;}
.spark{display:flex;align-items:flex-end;gap:2px;height:46px;margin-top:6px;}
.spark i{flex:1;background:var(--brand);opacity:.8;border-radius:2px 2px 0 0;min-height:2px;}
.ov2{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px;}
.busy{display:grid;grid-template-columns:minmax(0,1fr) 46px;gap:2px 10px;align-items:center;font-size:14px;}
.busy .bar{margin:0 0 4px;grid-column:1/3;}
.busy .n{text-align:right;color:var(--muted);font-size:12px;}
.vc{margin-bottom:8px;}.vc b{font-size:13px;}
.vcu{display:inline-flex;align-items:center;gap:5px;background:var(--panel2);border-radius:999px;
padding:1px 9px 1px 2px;margin:3px 4px 0 0;font-size:13px;}
.vcu img{width:20px;height:20px;border-radius:50%;}
.chtable td{vertical-align:middle;}
.chtable .act{color:var(--muted);font-size:12px;white-space:nowrap;}
@media(max-width:820px){
  header{flex-wrap:wrap;}
  header .muted{display:none;}
  .live-bar select{max-width:none;flex:1 1 100%;}
  .fi{padding:7px 9px;}
  .fh .ts{margin-left:0;}
  .ch-tools{margin-left:0;}
  table{font-size:14px;}
  .chtable td:nth-child(2){display:none;}
}
/* Profile page */
.prof{max-width:720px;margin:0 auto;padding:24px 20px;}
.prof-top{display:flex;gap:18px;align-items:center;}
.prof-top img{width:96px;height:96px;border-radius:50%;}
.prof-name{font-size:24px;font-weight:700;}
.prof-user{color:var(--muted);}
.prof-roles{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;}
.prof-role{font-size:12px;border:1px solid var(--line);border-radius:999px;padding:2px 10px;display:flex;align-items:center;gap:5px;}
.prof-role .dot{width:8px;height:8px;border-radius:50%;}
.prof-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-top:18px;}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;}
.stat .k{color:var(--muted);font-size:12px;}
.stat .v{font-size:20px;font-weight:700;margin-top:2px;}
.prof-sec{margin-top:22px;}
.prof-sec h3{font-size:15px;margin:0 0 8px;}
.bar{height:8px;border-radius:6px;background:var(--panel2);overflow:hidden;margin:4px 0 8px;}
.bar > i{display:block;height:100%;background:var(--brand);}
.emoji-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:8px;}
.emoji{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 6px;text-align:center;}
.emoji img{width:44px;height:44px;object-fit:contain;}
.emoji .en{display:block;margin-top:6px;font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.emoji .tag{font-size:9px;color:var(--brand);}
.ie{width:1.375em;height:1.375em;object-fit:contain;vertical-align:-0.3em;}
.jumbo .ie{width:2.6em;height:2.6em;}
.mention{background:#5865f233;color:#c9cdfb;border-radius:3px;padding:0 2px;font-weight:500;}
.sticker{max-width:160px;max-height:160px;border-radius:8px;margin-top:4px;display:block;}
.rx .ie{width:1.1em;height:1.1em;vertical-align:-0.2em;}
.tile:not(.file),.att img{cursor:zoom-in;}
.lb{position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.88);display:flex;align-items:center;justify-content:center;}
.lb[hidden]{display:none;}
.lb-stage{max-width:94vw;max-height:84vh;display:flex;align-items:center;justify-content:center;}
.lb-stage img,.lb-stage video{max-width:94vw;max-height:84vh;border-radius:8px;box-shadow:0 10px 40px rgba(0,0,0,.6);}
.lb-x{position:absolute;top:14px;right:20px;background:none;border:0;color:#fff;font-size:34px;line-height:1;cursor:pointer;opacity:.85;}
.lb-x:hover{opacity:1;}
.lb-nav{position:absolute;top:50%;transform:translateY(-50%);background:rgba(0,0,0,.4);border:0;color:#fff;
font-size:46px;width:62px;height:88px;cursor:pointer;border-radius:10px;opacity:.7;}
.lb-nav:hover{opacity:1;background:rgba(0,0,0,.6);}
.lb-prev{left:12px;}.lb-next{right:12px;}
.lb-count{position:absolute;top:18px;left:22px;color:#b5bac1;font-size:13px;}
.lb-bar{position:absolute;bottom:14px;left:0;right:0;display:flex;justify-content:center;gap:16px;
align-items:center;color:#dbdee1;font-size:13px;padding:0 20px;flex-wrap:wrap;}
.lb-act{display:flex;gap:16px;}
.lb-act a{color:#00a8fc;text-decoration:none;}
.lb-act a:hover{text-decoration:underline;}
@media(max-width:600px){.lb-nav{width:46px;height:62px;font-size:34px;}.lb-stage img,.lb-stage video{max-height:74vh;}}
"""


def layout(title: str, body: str, *, user: Optional[tuple[int, str]] = None, wide: bool = False,
           head_extra: str = "") -> web.Response:
    nav = ""
    if user is not None:
        nav = (f'<span class="muted">{esc(user[1])}</span>'
               f'<a class="btn sm" href="/logout">Log out</a>')
    inner = body if wide else f"<div class='wrap'>{body}</div>"
    page = (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{esc(title)} · SYKE</title><style>{STYLE}</style>{head_extra}</head><body>"
        f"<header><span class='brand'>SYKE</span> <a class='btn sm' href='/'>Servers</a>"
        f" <a class='btn sm' href='/live'>Live</a>"
        f" <a class='btn sm' href='/dms'>DMs</a>"
        f"<span class='sp'></span>{nav}</header>{inner}</body></html>"
    )
    return web.Response(text=page, content_type="text/html")


def flash(request: web.Request) -> str:
    kind = request.query.get("ok")
    if kind:
        return f"<div class='note ok'>{esc(kind)}</div>"
    err = request.query.get("err")
    if err:
        return f"<div class='note err'>{esc(err)}</div>"
    return ""


LIVE_JS = (
    "var feed=document.getElementById('feed'),empty=document.getElementById('feed-empty'),"
    "sel=document.getElementById('fsel'),q=document.getElementById('fq'),pb=document.getElementById('pause'),"
    "rate=document.getElementById('rate'),paused=false,held=[],times=[],MAX=400;"
    "function fmt(s){var d=new Date(s*1000);return d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',"
    "second:'2-digit'});}"
    "function stamp(r){r.querySelectorAll('time[data-ts]').forEach(function(e){e.textContent=fmt(+e.dataset.ts);});}"
    "function kinds(){var on={};document.querySelectorAll('.live-kinds input').forEach(function(i){"
    "if(i.checked)on[i.value]=1;});return on;}"
    "function show(n,on){var v=sel.value,t=q.value.trim().toLowerCase();"
    "var ok=on[n.dataset.k]&&(!v||n.dataset[sel.dataset.attr]===v)&&(!t||n.textContent.toLowerCase().indexOf(t)>-1);"
    "n.style.display=ok?'':'none';}"
    "function refilter(){var on=kinds();feed.querySelectorAll('.fi').forEach(function(n){show(n,on);});"
    "empty.style.display=feed.querySelector('.fi')?'none':'';"
    "try{localStorage.setItem('syke.live.kinds',JSON.stringify(on));}catch(e){}}"
    "try{var saved=JSON.parse(localStorage.getItem('syke.live.kinds')||'null');if(saved)"
    "document.querySelectorAll('.live-kinds input').forEach(function(i){i.checked=!!saved[i.value];});}catch(e){}"
    "document.querySelectorAll('.live-kinds input').forEach(function(i){i.onchange=refilter;});"
    "sel.onchange=refilter;q.oninput=refilter;"
    "function add(h){var t=document.createElement('div');t.innerHTML=h;var n=t.firstElementChild;if(!n)return;"
    "stamp(n);show(n,kinds());n.classList.add('new');feed.insertBefore(n,feed.firstChild);"
    "while(feed.children.length>MAX)feed.removeChild(feed.lastChild);empty.style.display='none';}"
    "function flush(){held.reverse().forEach(add);held=[];pb.textContent='Pause';}"
    "pb.onclick=function(){paused=!paused;if(paused){pb.textContent='Resume';}else flush();};"
    "document.getElementById('clear').onclick=function(){feed.innerHTML='';refilter();};"
    "function tick(){var now=Date.now();times=times.filter(function(t){return now-t<60000;});"
    "rate.textContent=times.length+' events in the last minute';}setInterval(tick,5000);"
    "var ws;function dot(on){var d=document.getElementById('live-dot');if(d){d.classList.toggle('on',on);"
    "d.title=on?'Live':'Reconnecting…';}}"
    "function connect(){ws=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host"
    "+location.pathname.replace(/\\/$/,'')+'/ws');ws.onopen=function(){dot(true);};"
    "ws.onmessage=function(ev){var d;try{d=JSON.parse(ev.data);}catch(e){return;}if(d.t!=='feed')return;"
    "times.push(Date.now());if(paused){held.push(d.html);pb.textContent='Resume ('+held.length+' new)';}"
    "else add(d.html);tick();};"
    "ws.onclose=function(){dot(false);setTimeout(connect,3000);};ws.onerror=function(){try{ws.close();}catch(e){}};}"
    "stamp(feed);refilter();tick();connect();"
)


@web.middleware
async def compress_html(request: web.Request, handler):
    """Gzip pages and HTML fragments: chat pages are big and mostly repeated markup."""
    response = await handler(request)
    if isinstance(response, web.Response) and not isinstance(response, web.FileResponse) \
            and (response.content_type or "").startswith(("text/", "application/json")) \
            and response.body is not None and len(response.body) > 1024:
        response.enable_compression()
    return response


class WebDashboard:
    def __init__(self, bot) -> None:
        self.bot = bot
        self.settings = bot.settings
        self.app = web.Application(middlewares=[compress_html])
        self._count_cache: dict[int, tuple[float, tuple[int, int]]] = {}
        self.runner: web.AppRunner | None = None
        # channel_id -> set of live WebSocket connections watching that channel
        self._subs: dict[int, set] = defaultdict(set)
        self._add_routes()
        from .web_live import LiveHub
        self.live = LiveHub(self)   # gateway events -> chat view and Live page

    # Lifecycle

    async def start(self) -> None:
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "0.0.0.0", self.settings.web_port)
        await site.start()
        log.info("Owner dashboard listening on port %s", self.settings.web_port)

    async def close(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()

    def _add_routes(self) -> None:
        a = self.app.router.add_get
        p = self.app.router.add_post
        a("/", self.home)
        a("/privacy", self.privacy_page)
        a("/terms", self.terms_page)
        a("/login", self.login)
        a("/callback", self.callback)
        a("/logout", self.logout)
        a("/g/{gid}", self.server)
        a("/g/{gid}/emojis", self.server_emojis)
        a("/g/{gid}/u/{uid}", self.member_profile)
        a("/dms", self.dms_page)
        a("/dm/{uid}", self.dm_view)
        a("/dm/{uid}/messages", self.dm_messages)
        a("/g/{gid}/alts", self.alt_scan)
        a("/g/{gid}/memory", self.memory_page)
        p("/g/{gid}/memory/remove", self.memory_remove)
        p("/g/{gid}/memory/export", self.memory_export)
        a("/g/{gid}/memory/export/{name}", self.memory_download)
        a("/g/{gid}/strip", self.strip_page)
        a("/g/{gid}/announce", self.announce_page)
        p("/g/{gid}/announce", self.announce_send)
        a("/live", self.live_page)
        a("/live/ws", self.live_ws)
        a("/g/{gid}/live", self.live_page)
        a("/g/{gid}/live/ws", self.live_ws)
        a("/g/{gid}/suggest", self.search_suggest)
        a("/g/{gid}/c/{cid}", self.channel)
        a("/g/{gid}/c/{cid}/messages", self.channel_messages)
        a("/g/{gid}/c/{cid}/m/{mid}/reactions", self.message_reactions)
        a("/g/{gid}/c/{cid}/media", self.channel_media)
        a("/g/{gid}/c/{cid}/media/page", self.channel_media_page)
        a("/g/{gid}/c/{cid}/ws", self.channel_ws)
        p("/g/{gid}/c/{cid}/say", self.say)
        p("/g/{gid}/mod", self.moderate)
        p("/g/{gid}/settings", self.change_setting)
        p("/g/{gid}/leave", self.leave)
        p("/g/{gid}/rescan", self.rescan)
        p("/g/{gid}/clear", self.clear_data)

    # Auth plumbing

    def _user(self, request: web.Request) -> tuple[int, str] | None:
        token = request.cookies.get(auth.SESSION_COOKIE, "")
        return auth.session_user(self.settings.web_secret, token, self.settings.owner_ids)

    def _secure(self, request: web.Request) -> bool:
        return base_url(request, self.settings).startswith("https")

    def _set_session(self, response: web.Response, token: str, request: web.Request) -> None:
        response.set_cookie(auth.SESSION_COOKIE, token, max_age=auth.SESSION_TTL, httponly=True,
                            samesite="Lax", secure=self._secure(request), path="/")

    def _check_csrf(self, request: web.Request, data, user_id: int) -> bool:
        return auth.valid_csrf(self.settings.web_secret, data.get("csrf", ""), user_id)

    # OAuth

    async def login(self, request: web.Request) -> web.Response:
        if self._user(request) is not None:
            raise web.HTTPFound("/")
        state = auth.make_state(self.settings.web_secret)
        url = auth.authorize_url(self.settings.web_client_id, auth.redirect_uri(base_url(request, self.settings)),
                                 state)
        raise web.HTTPFound(url)

    async def callback(self, request: web.Request) -> web.Response:
        if not auth.valid_state(self.settings.web_secret, request.query.get("state", "")):
            return layout("Login", "<div class='note err'>That login link expired. "
                                   "<a href='/login'>Try again.</a></div>")
        code = request.query.get("code", "")
        if not code:
            raise web.HTTPFound("/login")
        redirect = auth.redirect_uri(base_url(request, self.settings))
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                token_resp = await client.post(
                    auth.OAUTH_TOKEN,
                    data=auth.token_request(self.settings.web_client_id, self.settings.web_client_secret, code,
                                            redirect),
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                token_resp.raise_for_status()
                access = token_resp.json().get("access_token", "")
                me = await client.get(auth.OAUTH_USER, headers={"Authorization": f"Bearer {access}"})
                me.raise_for_status()
                who = me.json()
        except httpx.HTTPError:
            log.warning("OAuth exchange failed", exc_info=True)
            return layout("Login", "<div class='note err'>Discord login failed. "
                                   "<a href='/login'>Try again.</a></div>")
        uid = int(who.get("id", 0))
        if uid not in self.settings.owner_ids:
            log.warning("Non-owner %s (%s) tried to sign in", who.get("username"), uid)
            return layout("Not allowed", "<div class='note err'>This dashboard is for SYKE's owners only.</div>")
        name = who.get("global_name") or who.get("username") or "owner"
        response = web.HTTPFound("/")
        self._set_session(response, auth.make_session(self.settings.web_secret, uid, name), request)
        raise response

    async def logout(self, request: web.Request) -> web.Response:
        response = web.HTTPFound("/login")
        response.del_cookie(auth.SESSION_COOKIE, path="/")
        raise response

    # Helpers

    def _csrf(self, user_id: int) -> str:
        return auth.csrf_token(self.settings.web_secret, user_id)

    def _hidden_csrf(self, user_id: int) -> str:
        return f"<input type='hidden' name='csrf' value='{esc(self._csrf(user_id))}'>"

    def _guild_or_404(self, request: web.Request) -> discord.Guild:
        try:
            gid = int(request.match_info["gid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text="bad server id")
        guild = self.bot.get_guild(gid)
        if guild is None:
            raise web.HTTPNotFound(text="SYKE isn't in that server")
        return guild

    async def _post_guild(self, request: web.Request) -> tuple[discord.Guild, dict, tuple[int, str]]:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        data = dict(await request.post())
        if not self._check_csrf(request, data, user[0]):
            raise web.HTTPForbidden(text="bad or missing CSRF token")
        return guild, data, user

    @staticmethod
    def _redirect(to: str, *, ok: str = "", err: str = "") -> web.Response:
        sep = "&" if "?" in to else "?"
        if ok:
            to = f"{to}{sep}ok={quote(ok)}"
        elif err:
            to = f"{to}{sep}err={quote(err)}"
        return web.HTTPFound(to)

    # Pages

    def _contact(self) -> str:
        contact = esc(self.bot.settings.contact)
        if not contact:
            return "SYKE's owners on Discord (ask in a server SYKE is in)"
        if "@" in contact and "." in contact.split("@")[-1] and " " not in contact:
            return f"<a href='mailto:{contact}'>{contact}</a>"
        return contact

    async def privacy_page(self, request: web.Request) -> web.Response:
        contact = self._contact()
        body = f"""
<div class='prof legal'>
<h1>SYKE privacy policy</h1>
<p class='muted'>Last updated {POLICY_DATE}</p>
<p>SYKE is a Discord bot. This page says what it collects, why, who can see it and how to get it deleted.</p>

<h2>What SYKE collects</h2>
<ul>
<li><b>Messages in tracked channels.</b> Server admins choose which channels SYKE reads. From those, SYKE stores
the message text, who sent it (Discord ID and display name), when, how many reactions it got and who it replied
to. SYKE skips bot commands where it can.</li>
<li><b>DMs with SYKE.</b> Messages people send SYKE in DMs, and SYKE's replies, stay in the DM on Discord. SYKE
keeps a list of who it has DM conversations with and when.</li>
<li><b>What SYKE remembers about people.</b> How it feels about you (from how you talk to it), things you said
about your own life (like an exam on Friday), running jokes and nicknames, and short notes of past conversations
with it. If you say you're under 18, SYKE remembers that so it never sends you anything freaky.</li>
<li><b>Feature data.</b> Things you do with SYKE's features: coins and items, music likes and history, quotes,
polls, achievements, moderation cases and similar.</li>
<li><b>Roles and pictures.</b> When SYKE answers you it reads your server roles and any picture you sent with
the message. Neither is stored.</li>
</ul>

<h2>What it's used for</h2>
<p>Only to run SYKE's features: chat replies in the server's style, profiles, Wrapped, quotes, the economy, music,
moderation and the owner dashboard. SYKE doesn't sell data, doesn't use it for ads and doesn't share it with
anyone except the services below.</p>

<h2>Services SYKE uses</h2>
<ul>
<li><b>OpenAI</b> (or Anthropic, if configured) receives the recent chat, your message and any picture you sent,
to write SYKE's reply. Their API terms say this data isn't used to train their models.</li>
<li><b>Railway</b> hosts SYKE and its database.</li>
<li><b>Lavalink and YouTube</b> play music; they get the song searches.</li>
</ul>

<h2>Who can see it</h2>
<p>Other members see what features show (like profiles, quotes or leaderboards). SYKE's owners can view stored
chats and DM conversations with SYKE on a private, owner-only dashboard, to moderate and to fix problems.
Nobody else has access.</p>

<h2>Your choices</h2>
<ul>
<li><b>Opt out:</b> <code>optout</code> in a server makes SYKE stop reading and judging you there and deletes
the messages and memories it stored about you in that server. <code>optin</code> undoes it.</li>
<li><b>Delete everything:</b> ask {contact} and your data is deleted from every server, including DM records.</li>
<li><b>Server data:</b> server admins can ask {contact} to delete a whole server's data, for example after
removing SYKE.</li>
</ul>

<h2>How long it's kept</h2>
<p>Until you opt out or ask for deletion, or until a server asks for its data to be deleted. Messages people
delete on Discord may stay in SYKE's copy until then.</p>

<h2>Children</h2>
<p>SYKE follows Discord's age rules (13+). Freaky features only run in channels Discord marks age-restricted
(18+), never in DMs, and never with anyone who has said they're under 18.</p>

<h2>Contact</h2>
<p>Questions or deletion requests: {contact}.</p>
<p class='muted'><a href='/terms'>Terms of service</a></p>
</div>"""
        return layout("Privacy policy", body, user=self._user(request))

    async def terms_page(self, request: web.Request) -> web.Response:
        contact = self._contact()
        body = f"""
<div class='prof legal'>
<h1>SYKE terms of service</h1>
<p class='muted'>Last updated {POLICY_DATE}</p>
<p>By adding SYKE to a server or using it, you agree to these terms and to
<a href='https://discord.com/terms'>Discord's Terms of Service</a> and
<a href='https://discord.com/guidelines'>Community Guidelines</a>.</p>
<ul>
<li><b>Use it fairly.</b> Don't use SYKE to harass, threaten or spam people, to get around Discord's rules, or
to break the law. SYKE's owners can block anyone or any server from using it.</li>
<li><b>It's a joke bot.</b> SYKE roasts, jokes and talks in the server's style, with AI. Its replies can be
wrong, rude or dark depending on the server's settings; they aren't facts or advice. Server admins choose how
edgy it is (<code>edge</code>, <code>freaky</code>, <code>talkative</code>) and are responsible for those
choices in their server.</li>
<li><b>Age.</b> You must meet Discord's minimum age. Freaky features are only for age-restricted (18+)
channels.</li>
<li><b>Coins aren't money.</b> SYKE's coins and items have no real-world value and can't be bought or sold.</li>
<li><b>No guarantees.</b> SYKE is provided as is. It can go offline, lose data or change at any time.</li>
<li><b>Privacy.</b> See the <a href='/privacy'>privacy policy</a>.</li>
</ul>
<p>Questions: {contact}.</p>
</div>"""
        return layout("Terms of service", body, user=self._user(request))

    async def home(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            return layout("Sign in", (
                "<h1>SYKE owner dashboard</h1>"
                "<p class='muted'>Every server SYKE is in, their channels and chats, "
                "and controls. Owners only.</p>"
                "<p><a class='btn brand' href='/login'>Log in with Discord</a></p>"
                "<p class='muted'><a href='/privacy'>Privacy policy</a> · <a href='/terms'>Terms of service</a></p>"
            ))
        guilds = sorted(self.bot.guilds, key=lambda g: g.member_count or 0, reverse=True)
        servers, members = self.bot.reach()
        cards = []
        total_hour = 0
        for g in guilds:
            tracked, stored = self._counts(g.id)
            act = self.live.activity_summary(g.id)
            total_hour += act["hour"]
            voice = sum(len(getattr(v, "members", []) or []) for v in getattr(g, "voice_channels", []) or [])
            icon = (f"<img src='{esc(g.icon.url)}' width='40' height='40' style='border-radius:8px' loading='lazy'>"
                    if g.icon else "")
            busy = f"<span class='chip perm'>{act['hour']} msgs/hr</span>" if act["hour"] else ""
            vc = f"<span class='chip'>🔊 {voice} in voice</span>" if voice else ""
            cards.append(
                f"<div class='card srv' data-name='{esc(g.name.lower())}'><div class='row'>{icon}<div>"
                f"<h3><a href='/g/{g.id}'>{esc(g.name)}</a></h3>"
                f"<div class='muted'>{g.member_count or 0} members · <a href='/g/{g.id}/live'>live</a></div></div></div>"
                f"<div class='row' style='margin-top:10px'>{busy}{vc}"
                f"<span class='chip'>{tracked} watched</span>"
                f"<span class='chip'>{stored:,} stored msgs</span>"
                f"<span class='chip'>prefix {esc(self.bot.display_prefix(g.id))}</span></div></div>"
            )
        find = ("<input id='srvq' type='search' placeholder='Find a server…' autocomplete='off' "
                "style='max-width:320px;margin-top:10px'>"
                "<script>document.getElementById('srvq').oninput=function(){var t=this.value.toLowerCase();"
                "document.querySelectorAll('.srv').forEach(function(c){c.style.display="
                "c.dataset.name.indexOf(t)>-1?'':'none';});};</script>") if len(guilds) > 6 else ""
        body = (f"{flash(request)}<h1>{servers} server{'' if servers == 1 else 's'} · {members:,} members</h1>"
                f"<div class='muted'>{total_hour:,} messages in the last hour · "
                f"<a href='/live'>watch everything live →</a></div>{find}"
                f"<div class='grid' style='margin-top:14px'>{''.join(cards)}</div>")
        return layout("Servers", body, user=user)

    def _counts(self, guild_id: int) -> tuple[int, int]:
        """(watched channels, stored messages), cached for a minute: COUNT(*) on a big corpus isn't free."""
        hit = self._count_cache.get(guild_id)
        if hit and time.monotonic() - hit[0] < 60:
            return hit[1]
        value = (len(self.bot.storage.tracked(guild_id)), self.bot.storage.corpus_size(guild_id)[0])
        self._count_cache[guild_id] = (time.monotonic(), value)
        return value

    def _overview(self, guild: discord.Guild) -> str:
        act = self.live.activity_summary(guild.id)
        peak = max(act["buckets"]) or 1
        spark = "".join(f"<i style='height:{max(4, round(n / peak * 100))}%' title='{n} messages'></i>"
                        for n in act["buckets"])
        voice_channels = [v for v in getattr(guild, "voice_channels", []) or [] if getattr(v, "members", None)]
        in_voice = sum(len(v.members) for v in voice_channels)
        hours = max(1, round((time.time() - act["since"]) / 3600))
        span = "24h" if hours >= 24 else f"{hours}h (since SYKE restarted)"
        stats = (f"<div class='ov'>"
                 f"<div class='stat'><div class='k'>Last hour</div><div class='v'>{act['hour']:,} "
                 f"<small>msgs · {act['people_hour']} people</small></div></div>"
                 f"<div class='stat'><div class='k'>Last {span}</div><div class='v'>{act['day']:,} "
                 f"<small>msgs · {act['people_day']} people</small></div><div class='spark'>{spark}</div></div>"
                 f"<div class='stat'><div class='k'>In voice now</div><div class='v'>{in_voice}</div></div>"
                 f"<div class='stat'><div class='k'>Members</div><div class='v'>{guild.member_count or 0:,}</div></div>"
                 f"</div>")
        top = act["channels"][:8]
        most = top[0][1] if top else 1
        busy = "".join(
            f"<a href='/g/{guild.id}/c/{cid}'>#{esc(getattr(guild.get_channel(cid), 'name', cid))}</a>"
            f"<span class='n'>{n}</span><div class='bar'><i style='width:{round(n / most * 100)}%'></i></div>"
            for cid, n in top)
        busy_html = (f"<div class='busy'>{busy}</div>" if busy else
                     "<div class='muted'>No messages since SYKE started watching.</div>")
        vc_rows = []
        for v in voice_channels[:12]:
            people = "".join(
                f"<span class='vcu'><img src='{esc(getattr(getattr(m, 'display_avatar', None), 'url', ''))}' "
                f"alt='' loading='lazy'>{esc(m.display_name)}"
                + (" 🔇" if getattr(getattr(m, "voice", None), "self_mute", False) else "")
                + (" 📺" if getattr(getattr(m, "voice", None), "self_stream", False) else "") + "</span>"
                for m in v.members[:25])
            vc_rows.append(f"<div class='vc'><b>🔊 {esc(v.name)}</b><div>{people}</div></div>")
        voice_html = "".join(vc_rows) or "<div class='muted'>Nobody is in voice.</div>"
        raw = getattr(guild, "members", [])
        members = [m for m in (raw.values() if isinstance(raw, dict) else raw)
                   if getattr(m, "joined_at", None) and not getattr(m, "bot", False)]
        recent = sorted(members, key=lambda m: m.joined_at, reverse=True)[:8]
        joins = "".join(
            f"<a class='vcu' href='/g/{guild.id}/u/{m.id}'><img src='{esc(getattr(getattr(m, 'display_avatar', None), 'url', ''))}' "
            f"alt='' loading='lazy'>{esc(m.display_name)} <span class='muted'>"
            f"<time data-ts='{int(m.joined_at.timestamp())}' class='rel'></time></span></a>" for m in recent)
        joins_html = joins or "<div class='muted'>No member list (the Members intent is off).</div>"
        return (stats + "<div class='ov2'>"
                f"<div class='card'><h3>Busiest channels <span class='muted'>· last {span}</span></h3>{busy_html}</div>"
                f"<div class='card'><h3>Voice right now</h3>{voice_html}</div>"
                f"<div class='card'><h3>Newest members</h3><div>{joins_html}</div></div></div>"
                "<script>document.querySelectorAll('time.rel').forEach(function(t){var s=Date.now()/1000-t.dataset.ts,"
                "u=s<3600?Math.round(s/60)+'m':s<86400?Math.round(s/3600)+'h':Math.round(s/86400)+'d';"
                "t.textContent=u+' ago';});</script>")

    async def server(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        csrf = self._hidden_csrf(user[0])
        tracked = set(self.bot.storage.tracked(guild.id))
        per_channel = dict(self.live.activity_summary(guild.id)["channels"])
        rows = []
        for ch in guild.text_channels:
            can = ch.permissions_for(guild.me).read_message_history
            star = "⭐ " if ch.id in tracked else ""
            link = f"<a href='/g/{guild.id}/c/{ch.id}'>#{esc(ch.name)}</a>" if can else f"#{esc(ch.name)}"
            track_btn = (f"<form class='inline' method='post' action='/g/{guild.id}/settings'>{csrf}"
                         f"<input type='hidden' name='field' value='{'untrack' if ch.id in tracked else 'track'}'>"
                         f"<input type='hidden' name='value' value='{ch.id}'>"
                         f"<button class='btn sm'>{'Untrack' if ch.id in tracked else 'Track'}</button></form>")
            busy = per_channel.get(ch.id, 0)
            rows.append(f"<tr><td>{star}{link}</td><td class='muted'>{'' if can else 'no access'}</td>"
                        f"<td class='act'>{f'{busy} today' if busy else ''}</td><td>{track_btn}</td></tr>")
        prefix = esc(self.bot.display_prefix(guild.id))
        tz = esc(self.bot.storage.timezone(guild.id) or self.settings.default_timezone)
        settings_form = (
            f"<form method='post' action='/g/{guild.id}/settings' class='card'>{csrf}"
            f"<h3>Settings</h3>"
            f"<label>Prefix</label><input name='prefix' value='{prefix}' maxlength='5'>"
            f"<label>Timezone</label><input name='timezone' value='{tz}'>"
            f"<input type='hidden' name='field' value='bulk'>"
            f"<div style='margin-top:10px'><button class='btn brand'>Save</button></div></form>"
        )
        danger = (
            f"<div class='card'><h3>Maintenance</h3>"
            f"<div class='row'>"
            f"<form method='post' action='/g/{guild.id}/rescan'>{csrf}<button class='btn sm'>Rescan now</button></form>"
            f"<form method='post' action='/g/{guild.id}/clear' onsubmit=\"return confirm('Delete all stored "
            f"messages for this server?')\">{csrf}<button class='btn sm'>Clear stored data</button></form>"
            f"<form method='post' action='/g/{guild.id}/leave' onsubmit=\"return confirm('Make SYKE leave "
            f"{esc(guild.name)}?')\">{csrf}<button class='btn danger sm'>Leave server</button></form>"
            f"</div></div>"
        )
        mod = self._mod_form(guild, user[0])
        emoji_count = len(getattr(guild, "emojis", ()))
        body = (
            f"{flash(request)}<h1>{esc(guild.name)}</h1>"
            f"<div class='muted'>{guild.member_count or 0} members · owner "
            f"{esc(getattr(guild.owner, 'display_name', guild.owner_id))} · "
            f"<a href='/g/{guild.id}/emojis'>{emoji_count} emojis</a> · "
            f"<a href='/g/{guild.id}/alts'>🔎 Alt &amp; raid scan</a> · "
            f"<a href='/g/{guild.id}/memory'>🧠 Memory</a> · "
            f"<a href='/g/{guild.id}/strip'>🏢 SYKE Inc.</a> · "
            f"<a href='/g/{guild.id}/announce'>📣 Announce features</a> · "
            f"<a href='/g/{guild.id}/live'><b>● Live feed</b></a></div>"
            f"{self._overview(guild)}"
            f"<h2>Channels</h2><table class='chtable'>{''.join(rows) or '<tr><td>No text channels</td></tr>'}</table>"
            f"<h2>Controls</h2><div class='grid'>{settings_form}{mod}{danger}</div>"
        )
        return layout(guild.name, body, user=user)

    async def server_emojis(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        emojis = sorted(getattr(guild, "emojis", ()), key=lambda e: (e.animated, e.name.lower()))
        tiles = []
        for e in emojis:
            tag = "<span class='tag'>GIF</span>" if e.animated else ""
            tiles.append(f"<div class='emoji'><a href='{esc(e.url)}' target='_blank' rel='noreferrer'>"
                         f"<img src='{esc(e.url)}' alt='{esc(e.name)}' loading='lazy'></a>"
                         f"<span class='en'>:{esc(e.name)}: {tag}</span></div>")
        stickers = getattr(guild, "stickers", ())
        sticker_html = ""
        if stickers:
            scards = []
            for s in stickers:
                url = getattr(s, "url", "")
                scards.append(f"<div class='emoji'><a href='{esc(url)}' target='_blank' rel='noreferrer'>"
                              f"<img src='{esc(url)}' alt='{esc(s.name)}' loading='lazy'></a>"
                              f"<span class='en'>{esc(s.name)}</span></div>")
            sticker_html = f"<h2>Stickers ({len(stickers)})</h2><div class='emoji-grid'>{''.join(scards)}</div>"
        grid = f"<div class='emoji-grid'>{''.join(tiles)}</div>" if tiles else \
            "<div class='dc-empty'>This server has no custom emojis.</div>"
        body = (f"<div class='muted'><a href='/g/{guild.id}'>← {esc(guild.name)}</a></div>"
                f"<h1>Emojis ({len(emojis)})</h1>{grid}{sticker_html}")
        return layout(f"{guild.name} emojis", body, user=user)

    def _mod_form(self, guild: discord.Guild, user_id: int) -> str:
        csrf = self._hidden_csrf(user_id)
        kinds = "".join(f"<label class='muted'><input type='checkbox' style='width:auto' name='kind' "
                        f"value='{k}'> {esc(v[0])}</label>" for k, v in KINDS.items())
        return (
            f"<form method='post' action='/g/{guild.id}/mod' class='card'>{csrf}"
            f"<h3>Moderate</h3>"
            f"<label>Member ID</label><input name='user_id' placeholder='e.g. 1342786189576634398' required>"
            f"<label>Action</label><select name='action'>"
            f"<option value='timeout'>Timeout</option><option value='restrict'>Restrict</option>"
            f"<option value='kick'>Kick</option><option value='ban'>Ban</option>"
            f"<option value='unrestrict'>Unrestrict</option><option value='untimeout'>Untimeout</option>"
            f"<option value='unban'>Unban</option></select>"
            f"<label>Duration (timeout/restrict, e.g. 10m, 2h, blank = forever)</label><input name='duration'>"
            f"<div class='row' style='margin-top:6px'>{kinds}</div>"
            f"<label>Reason</label><input name='reason'>"
            f"<div style='margin-top:10px'><button class='btn brand'>Apply</button></div></form>"
        )

    def _channel_or_404(self, request: web.Request, guild: discord.Guild):
        try:
            cid = int(request.match_info["cid"])
        except ValueError:
            raise web.HTTPNotFound(text="bad channel id")
        channel = guild.get_channel_or_thread(cid) if hasattr(guild, "get_channel_or_thread") else guild.get_channel(cid)
        if channel is None or not hasattr(channel, "history") or not hasattr(channel, "send"):
            raise web.HTTPNotFound(text="no such channel")
        return channel

    def _sidebar(self, guild: discord.Guild, active_id: int) -> str:
        """Channel list grouped by category, Discord-style, with a search box."""
        rows = [f"<a class='srv' href='/g/{guild.id}'>← {esc(guild.name)}</a>",
                "<input id='chsearch' class='chsearch' placeholder='Search channels' autocomplete='off'>",
                "<div id='chlist'>"]
        try:
            grouped = guild.by_category()
        except Exception:
            grouped = [(None, list(guild.channels))]
        for category, channels in grouped:
            visible = [c for c in channels if not isinstance(c, discord.CategoryChannel)]
            if not visible:
                continue
            if category is not None:
                rows.append(f"<div class='dc-cat'>{esc(category.name)}</div>")
            for ch in visible:
                if isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
                    rows.append(self._voice_block(guild, ch))
                    continue
                can = ch.permissions_for(guild.me).read_message_history
                on = " on" if ch.id == active_id else ""
                icon = "🧵" if isinstance(ch, discord.Thread) else "#"
                if can:
                    rows.append(f"<a class='dc-ch{on}' href='/g/{guild.id}/c/{ch.id}'>{icon} {esc(ch.name)}</a>")
                else:
                    rows.append(f"<div class='dc-ch voice' title='SYKE has no access'>🔒 {esc(ch.name)}</div>")
        rows.append("</div>")
        return f"<div class='dc-side'>{''.join(rows)}</div>"

    def _voice_block(self, guild: discord.Guild, ch) -> str:
        """A voice/stage channel plus whoever's connected, with their mute/deafen state."""
        members = list(getattr(ch, "members", []) or [])
        icon = "🎙️" if isinstance(ch, discord.StageChannel) else "🔊"
        count = f"<span class='vc-count'>{len(members)}</span>" if members else ""
        head = f"<div class='vc-head'>{icon} {esc(ch.name)}{count}</div>"
        rows = []
        for m in members:
            vs = getattr(m, "voice", None)
            badges = []
            if vs is not None:
                deaf = getattr(vs, "deaf", False) or getattr(vs, "self_deaf", False)
                mute = getattr(vs, "mute", False) or getattr(vs, "self_mute", False)
                srv = " (server)" if getattr(vs, "deaf", False) or getattr(vs, "mute", False) else ""
                if deaf:
                    badges.append(f"<span class='vb deaf' title='Deafened{srv}'>🔇</span>")
                elif mute:
                    badges.append(f"<span class='vb mut' title='Muted{srv}'>🎙️</span>")
                if getattr(vs, "self_stream", False):
                    badges.append("<span class='vb live' title='Streaming'>LIVE</span>")
                if getattr(vs, "self_video", False):
                    badges.append("<span class='vb cam' title='Camera on'>📹</span>")
            av = getattr(getattr(m, "display_avatar", None), "url", "")
            name = esc(getattr(m, "display_name", "member"))
            dim = " dim" if (vs is not None and (getattr(vs, "deaf", False) or getattr(vs, "self_deaf", False)
                                                  or getattr(vs, "mute", False) or getattr(vs, "self_mute", False))) else ""
            rows.append(
                f"<a class='vc-m{dim}' href='/g/{guild.id}/u/{m.id}'>"
                f"<img class='vc-av' src='{esc(av)}' alt='' loading='lazy'>"
                f"<span class='vc-name'>{name}</span>{''.join(badges)}</a>")
        body = f"<div class='vc-members'>{''.join(rows)}</div>" if rows else ""
        return f"<div class='dc-ch voice vc'>{head}{body}</div>"

    _SEARCH_CHIPS = (("from:", "from:"), ("mentions:", "mentions:"), ("in:", "in:"),
                     ("has:image", "has:image"), ("has:video", "has:video"), ("has:link", "has:link"),
                     ("has:file", "has:file"), ("has:embed", "has:embed"), ("pinned:true", "pinned:true"),
                     ("before:", "before:"), ("after:", "after:"), ("on:", "on:"))

    def _channel_header(self, guild: discord.Guild, channel, active: str, query: str = "",
                        here: bool = False) -> str:
        topic = getattr(channel, "topic", None)
        topic_html = f"<span class='topic'>{esc(topic[:120])}</span>" if topic else ""
        base = f"/g/{guild.id}/c/{channel.id}"
        chips = "".join(f"<button type='button' data-op='{op}'>{esc(label)}</button>" for label, op in self._SEARCH_CHIPS)
        search = (f"<form class='ch-search' method='get' action='{base}'>"
                  f"<div class='srch-wrap'>"
                  f"<input name='q' value='{esc(query)}' autocomplete='off' "
                  f"placeholder='Search the server — from:@user has:image pinned:true \"exact phrase\"' "
                  f"title='Searches the whole server. Operators: from: · mentions: · in:#channel · "
                  f"has:image|video|audio|file|link|embed|sticker|gif · pinned:true · "
                  f"before:/after:/on:YYYY-MM-DD · \"quoted phrase\"'>"
                  f"<button type='button' class='srch-ops' title='Filters' aria-label='Filters'>⚙</button>"
                  f"<div class='srch-menu' hidden><div class='srch-menu-t'>Add a filter</div>"
                  f"<div class='srch-chips'>{chips}</div></div></div>"
                  f"<label class='srch-here' title='Search only this channel'>"
                  f"<input type='checkbox' name='here' value='1'{' checked' if here else ''}> This channel</label>"
                  f"</form>")
        tabs = (f"<div class='ch-tabs'>"
                f"<a class='{'on' if active == 'chat' else ''}' href='{base}'>Chat</a>"
                f"<a class='{'on' if active == 'media' else ''}' href='{base}/media'>Media</a>"
                f"<a href='/g/{guild.id}/live'>Live feed</a></div>")
        tools = ("" if active != "chat" else
                 "<span class='ch-tools'><span id='live-dot' class='dot-live' title='Connecting…'></span>"
                 "<button id='hidedel' class='btn sm' type='button'>Hide deleted</button></span>")
        burger = ("<button class='dc-burger' type='button' aria-label='Channels' "
                  "onclick=\"this.closest('.dc').classList.toggle('show-side')\">☰</button>")
        return (f"<div class='dc-head'>{burger}<span class='hash'>#</span> "
                f"{esc(channel.name)}{topic_html}{search}{tabs}{tools}</div>")

    def _pretty_query(self, guild, query: str) -> str:
        """Show `from:<@id>`/`in:<#id>` tokens as `from:@Name`/`in:#channel` in the results header (HTML-safe)."""
        def mention(mo):
            m = guild.get_member(int(mo.group(1))) if hasattr(guild, "get_member") else None
            return "@" + esc(m.display_name) if m else mo.group(0)

        def chan(mo):
            c = guild.get_channel(int(mo.group(1))) if hasattr(guild, "get_channel") else None
            return "#" + esc(c.name) if c else mo.group(0)

        out = esc(query)
        out = re.sub(r"&lt;@!?(\d+)&gt;", mention, out)
        out = re.sub(r"&lt;#(\d+)&gt;", chan, out)
        return out

    def _highlight(self, text: str, terms) -> str:
        safe = esc(text)
        if isinstance(terms, str):
            terms = [terms] if terms else []
        parts = [re.escape(esc(t)) for t in terms if t]
        if not parts:
            return safe
        try:
            pattern = re.compile("|".join(parts), re.IGNORECASE)
        except re.error:
            return safe
        return pattern.sub(lambda mo: f"<mark>{mo.group(0)}</mark>", safe)

    @staticmethod
    def _result_text(m) -> str:
        """A one-line description of a message for search results, even if it's media-only."""
        txt = (getattr(m, "clean_content", None) or getattr(m, "content", "") or "").strip()
        if txt:
            return txt
        atts = getattr(m, "attachments", []) or []
        if atts:
            return f"📎 {getattr(atts[0], 'filename', 'attachment')}" + (f" +{len(atts) - 1}" if len(atts) > 1 else "")
        if getattr(m, "stickers", []):
            return "[sticker]"
        for e in getattr(m, "embeds", []) or []:
            return f"[embed] {esc(getattr(e, 'title', '') or '')}".strip()
        for c in walk_components(getattr(m, "components", []) or []):
            if _ctype(c) == "text_display":
                t = (getattr(c, "content", "") or "").strip()
                if t:
                    return t
        if getattr(m, "components", []):
            return "[card]"
        return "(no text)"

    def _search_targets(self, guild: discord.Guild, channel, f: SearchFilters, here: bool) -> list:
        """Which channels to search. Default is the whole server (every channel SYKE can read, current one first),
        like Discord; `in:#channel` narrows it, and the "this channel" toggle pins it to where you are."""
        if f.has_in:
            hits = [c for c in guild.text_channels
                    if c.id in f.in_ids or any(n in c.name.lower() for n in f.in_names)]
            return hits or [channel]
        if here:
            return [channel]
        readable = [c for c in guild.text_channels
                    if c.permissions_for(guild.me).read_message_history]
        readable.sort(key=lambda c: (c.id != channel.id, getattr(c, "position", 0)))
        return readable or [channel]

    async def _scan_live(self, guild, targets, f, newest) -> list:
        """Scan Discord history across the target channels for filters the corpus can't answer
        (has:/mentions:/pinned:, or any filter in a channel SYKE never stored). Capped so a server-wide scan
        stays bounded. A date filter is pushed into history(before=/after=) so the scan lands on the right slice
        instead of only the newest messages — otherwise `before:` in a busy channel would match nothing."""
        rows, per = [], max(60, SEARCH_SCAN // max(1, min(len(targets), SEARCH_CHANNELS)))
        hist = {"limit": per}
        if f.before is not None:
            hist["before"] = datetime.fromtimestamp(f.before, tz=timezone.utc)
        if f.after is not None:
            hist["after"] = datetime.fromtimestamp(f.after, tz=timezone.utc)
            hist["oldest_first"] = False      # newest-first within the window, so the cap keeps the latest
        for ch in targets[:SEARCH_CHANNELS]:
            if not ch.permissions_for(guild.me).read_message_history:
                continue
            got = 0
            with contextlib.suppress(discord.HTTPException):
                async for m in ch.history(**hist):
                    if message_matches(m, f):
                        rows.append((m.id, m.author.display_name, self._result_text(m),
                                     m.created_at.timestamp() if m.created_at else None, ch))
                        got += 1
                        if got >= SEARCH_CAP:
                            break
            if len(rows) >= SEARCH_CAP:
                break
        rows.sort(key=lambda r: r[3] or 0, reverse=newest)
        return rows

    @staticmethod
    def _roster(guild):
        members = getattr(guild, "members", None) or []
        return members.values() if isinstance(members, dict) else members

    def _resolve_names(self, guild, names: list[str]) -> tuple[set[int], list[str]]:
        """Turn display/global/user names into member ids (substring, case-insensitive). Returns the ids found
        and the names that matched nobody in the roster."""
        found: set[int] = set()
        missed: list[str] = []
        for want in names:
            w = want.lower()
            hits = {getattr(m, "id", 0) for m in self._roster(guild)
                    if any(nm and w in nm.lower() for nm in
                           (getattr(m, "display_name", None), getattr(m, "global_name", None),
                            getattr(m, "name", None)))}
            if hits:
                found |= hits
            else:
                missed.append(want)
        return found, missed

    async def _corpus_ids_for(self, guild_id: int, names: list[str]) -> tuple[set[int], list[str]]:
        """Resolve names to ids from the corpus of people who've posted (for when the member cache misses).
        Returns the ids found and the names that matched nobody at all."""
        found: set[int] = set()
        missed: list[str] = []
        for want in names:
            rows = await asyncio.to_thread(self.bot.storage.authors_matching, guild_id, want, 25)
            hits = {aid for aid, nm, _ in rows if nm and want in nm.lower()}
            if hits:
                found |= hits
            else:
                missed.append(want)
        return found, missed

    async def _run_search(self, guild, channel, f: SearchFilters, here: bool, newest: bool) -> tuple[list, bool]:
        """All matching rows (mid, name, content, created, channel) and whether a live scan was used."""
        targets = self._search_targets(guild, channel, f, here)
        mention_ids = set(f.mention_ids)
        if f.mention_names:
            resolved, missed = self._resolve_names(guild, f.mention_names)
            mention_ids |= resolved
            if missed:                      # member cache is sparse — fall back to who's actually posted
                more, still = await self._corpus_ids_for(guild.id, missed)
                mention_ids |= more
                if still:                   # a pinged name SYKE truly can't map: only a live scan can be sure
                    return await self._scan_live(guild, targets, f, newest), True
        if f.structural:
            return await self._scan_live(guild, targets, f, newest), True
        chan = {c.id: c for c in targets}
        stored = await asyncio.to_thread(
            self.bot.storage.search_guild, guild.id, f.terms,
            author_ids=sorted(f.from_ids) or None, channel_ids=list(chan),
            mention_ids=sorted(mention_ids) or None, before=f.before, after=f.after,
            newest=newest, limit=SEARCH_CAP)
        rows = []
        for mid, cid, aid, aname, content, created in stored:
            if f.from_names and not author_matches(aid, aname, f):
                continue
            ch = chan.get(cid)
            if ch is None:
                continue
            rows.append((mid, aname or f"user {aid}", content, created, ch))
        if rows:
            return rows, False
        # Nothing stored for these channels (SYKE may not have been collecting them): scan Discord live, so a
        # text search still finds messages the corpus never captured.
        return await self._scan_live(guild, targets, f, newest), True

    async def _search_html(self, guild: discord.Guild, channel, query: str, *,
                           here: bool = False, newest: bool = True, skip: int = 0) -> str:
        f = parse_search(query)
        if f.empty:
            return (f"<div class='sr-head'><span>Search {esc(guild.name)}</span></div>"
                    "<div class='dc-empty'>Type to search. Operators: <code>from:</code> <code>mentions:</code> "
                    "<code>has:</code> <code>in:</code> <code>pinned:</code> <code>before:</code> <code>after:</code> "
                    "<code>on:</code>, and <code>\"quoted phrases\"</code>.</div>")
        results, scanned = await self._run_search(guild, channel, f, here, newest)
        total = len(results)
        page = results[skip:skip + SEARCH_PAGE]
        scope = ("in this channel" if (here or (f.has_in and len(self._search_targets(guild, channel, f, here)) == 1))
                 else "across the server")
        shown = f"{total}{'+' if total >= SEARCH_CAP else ''} result" + ("" if total == 1 else "s")
        base = f"/g/{guild.id}/c/{channel.id}"
        qs = urlencode({"q": query})
        other = "old" if newest else "new"
        sort_links = (f"<span class='sr-sort'>Sort: "
                      f"<a class='{'on' if newest else ''}' href='{base}?{qs}&sort=new{'&here=1' if here else ''}'>Newest</a>"
                      f"<a class='{'' if newest else 'on'}' href='{base}?{qs}&sort=old{'&here=1' if here else ''}'>Oldest</a>"
                      f"</span>")
        clear = f"<a class='sr-clear' href='{base}'>✕ Clear</a>"
        head = (f"<div class='sr-head'><span>{shown} for <strong>{self._pretty_query(guild, query)}</strong> "
                f"{scope}</span>{sort_links}{clear}</div>")
        note = "<div class='note'>Scanning recent history — results may be partial.</div>" if scanned else ""
        if not results:
            return head + "<div class='dc-empty'>No messages matched.</div>"
        items = []
        for mid, name, content, created, ch in page:
            ts = f"<time class='ts' data-ts='{int(created)}'></time>" if created else ""
            where = f"<a class='sr-ch' href='/g/{guild.id}/c/{ch.id}'>#{esc(ch.name)}</a>"
            jump = f"<a class='jump' href='/g/{guild.id}/c/{ch.id}?to={mid}'>Jump →</a>" if mid else ""
            items.append(f"<div class='sr'><div class='head'><span class='name'>{esc(name)}</span>"
                         f"{where}{ts}{jump}</div>"
                         f"<div class='text'>{self._highlight(content, f.terms)}</div></div>")
        more = ""
        if skip + SEARCH_PAGE < total:
            nxt = urlencode({"q": query, "sort": "new" if newest else "old",
                             "skip": skip + SEARCH_PAGE, **({"here": "1"} if here else {})})
            more = f"<a class='sr-more' href='{base}?{nxt}'>Load more ({total - skip - SEARCH_PAGE} left)</a>"
        return head + note + "".join(items) + more

    @staticmethod
    def _is_message(x) -> bool:
        # Duck-typed: a resolved reference is a full message, not a bare stub.
        return hasattr(x, "author") and hasattr(x, "id") and hasattr(x, "content")

    @staticmethod
    def _name_colour(member) -> str:
        colour = getattr(getattr(member, "colour", None), "value", 0)
        return f" style='color:#{colour:06x}'" if colour else ""

    @staticmethod
    def _attachment_html(a) -> str:
        ct = (getattr(a, "content_type", None) or "").lower()
        url = esc(a.url)
        fn = esc(getattr(a, "filename", "file"))
        if ct.startswith("image"):
            return (f"<a class='att' href='{url}' data-lb='{url}' data-lb-type='image'>"
                    f"<img src='{url}' alt='{fn}' loading='lazy'></a>")
        if ct.startswith("video"):
            return (f"<div class='att'><video class='att-media' src='{url}' controls "
                    f"preload='metadata'></video></div>")
        if ct.startswith("audio"):
            return (f"<div class='att att-audio'><div class='fn'>🎵 {fn}</div>"
                    f"<audio src='{url}' controls preload='none'></audio></div>")
        kb = f"{a.size // 1024} KB" if getattr(a, "size", 0) else "file"
        return (f"<a class='att att-file' href='{url}' target='_blank' rel='noreferrer'>"
                f"<span class='fi'>📎</span><span class='fn'>{fn}<br><span class='muted'>{kb}</span></span></a>")

    @staticmethod
    def _media_in_text(content: str, skip: set) -> list[str]:
        """Inline previews for media URLs pasted into the message text (gifs, images, videos), like Discord's
        link preview. Skips any URL already shown as an attachment or embed so nothing renders twice."""
        out, seen = [], set()
        for mo in _MEDIA_URL.finditer(content or ""):
            url = mo.group(0)
            bare = url.split("?", 1)[0]
            if url in seen or url in skip or bare in skip:
                continue
            seen.add(url)
            if mo.group(1).lower() in _VIDEO_EXT:
                out.append(f"<div class='att'><video class='att-media' src='{esc(url)}' controls loop muted "
                           f"playsinline preload='metadata'></video></div>")
            else:
                out.append(f"<a class='att' href='{esc(url)}' data-lb='{esc(url)}' data-lb-type='image'>"
                           f"<img src='{esc(url)}' alt='' loading='lazy'></a>")
        return out

    @staticmethod
    def _media_urls_shown(m) -> set:
        """URLs Discord already renders for this message (attachments + embed media), so text previews can skip them."""
        shown = set()
        for a in getattr(m, "attachments", []) or []:
            for u in (getattr(a, "url", None), getattr(a, "proxy_url", None)):
                if u:
                    shown.add(u.split("?", 1)[0])
        for e in getattr(m, "embeds", []) or []:
            for obj in (getattr(e, "image", None), getattr(e, "thumbnail", None),
                        getattr(e, "video", None), e):
                u = getattr(obj, "url", None)
                if u:
                    shown.add(u.split("?", 1)[0])
        return shown

    def _forward_html(self, m, guild) -> str:
        """Render forwarded message snapshots (Discord 'Forward') as a quoted block."""
        snaps = getattr(m, "message_snapshots", None) or []
        blocks = []
        for s in snaps:
            names = _mention_names(s)
            inner = []
            content = getattr(s, "content", "") or ""
            if content.strip():
                inner.append(f"<div class='text'>{render_content(content, guild, names)}</div>")
            for st in getattr(s, "stickers", []) or []:
                url = getattr(st, "url", None)
                if url:
                    inner.append(f"<img class='sticker' src='{esc(url)}' alt='' loading='lazy'>")
            inner.extend(self._attachment_html(a) for a in getattr(s, "attachments", []) or [])
            inner.extend(self._embed_html(e, guild, names) for e in getattr(s, "embeds", []) or [])
            inner.append(self._components_html(getattr(s, "components", []) or [], guild, names))
            body = "".join(x for x in inner if x) or "<div class='text empty'>(no content)</div>"
            blocks.append(f"<div class='fwd'><div class='fwd-tag'>↪ Forwarded</div>{body}</div>")
        return "".join(blocks)

    @staticmethod
    def _emoji_html(e) -> str:
        if getattr(e, "id", None):
            url = getattr(e, "url", "") or f"https://cdn.discordapp.com/emojis/{e.id}.webp?size=48"
            return f"<img class='ie' src='{esc(url)}' alt='{esc(getattr(e, 'name', ''))}'>"
        return esc(str(e))

    def _reactions_bar(self, m) -> str:
        """The reaction chips under a message (an empty bar when there are none, so live updates can fill it)."""
        rx = []
        for r in getattr(m, "reactions", []) or []:
            mine = " me" if getattr(r, "me", False) else ""
            rx.append(f"<button type='button' class='rx rxc{mine}' title='See who reacted'>"
                      f"{self._emoji_html(r.emoji)} {r.count}</button>")
        return f"<div class='rxs'>{''.join(rx)}</div>" if rx else "<div class='rxs empty'></div>"

    def _one_message(self, m: discord.Message, prev: discord.Message | None,
                     refs: dict | None = None, deleted: set | None = None) -> str:
        author = m.author
        same = (prev is not None and prev.author.id == author.id
                and (m.created_at - prev.created_at).total_seconds() < 420
                and m.reference is None and prev.reference is None)
        avatar = getattr(getattr(author, "display_avatar", None), "url", "")
        colour = getattr(getattr(author, "colour", None), "value", 0)
        name_style = f" style='color:#{colour:06x}'" if colour else ""
        app = "<span class='app'>APP</span>" if getattr(author, "bot", False) else ""
        ts = int(m.created_at.timestamp())
        guild = getattr(m, "guild", None)
        reply = ""
        reftype = getattr(getattr(m.reference, "type", None), "name", "default") if m.reference else None
        # A forward's reference points at the source, not a reply — don't render a reply stub for it.
        if m.reference is not None and reftype != "forward":
            ref = m.reference.resolved
            if not self._is_message(ref) and refs:
                ref = refs.get(getattr(m.reference, "message_id", None)) or ref
            ref_mid = getattr(m.reference, "message_id", None)
            if self._is_message(ref):
                ref_av = getattr(getattr(ref.author, "display_avatar", None), "url", "")
                ref_name = getattr(ref.author, "display_name", "someone")
                snippet_txt = " ".join((ref.content or "").split())
                if snippet_txt:
                    snippet = render_content(snippet_txt[:120], guild, _mention_names(ref), inline=True)
                elif getattr(ref, "attachments", None):
                    snippet = "<span class='rmeta'>📎 attachment</span>"
                elif getattr(ref, "embeds", None) or getattr(ref, "stickers", None):
                    snippet = "<span class='rmeta'>embed</span>"
                else:
                    snippet = "<span class='rmeta'>(no text)</span>"
                jump = (f"https://discord.com/channels/{getattr(guild, 'id', 0)}/"
                        f"{getattr(m, 'channel', None) and m.channel.id}/{ref.id}")
                reply = (f"<div class='reply' data-jump='{ref.id}' data-href='{esc(jump)}'>"
                         f"<span class='ra'>↳</span><img class='rav' src='{esc(ref_av)}' alt=''>"
                         f"<span class='rn'{self._name_colour(ref.author)}>{esc(ref_name)}</span>"
                         f"<span class='rt'>{snippet}</span></div>")
            elif ref_mid and deleted and ref_mid in deleted:
                reply = ("<div class='reply'><span class='ra'>↳</span>"
                         "<span class='rt rmeta'>Original message was deleted</span></div>")
            else:
                # Unresolved but not known-deleted — a clickable stub, not a false "deleted".
                jump = (f"https://discord.com/channels/{getattr(guild, 'id', 0)}/"
                        f"{getattr(m, 'channel', None) and m.channel.id}/{ref_mid}")
                data = f" data-jump='{ref_mid}' data-href='{esc(jump)}'" if ref_mid else ""
                reply = (f"<div class='reply'{data}><span class='ra'>↳</span>"
                         "<span class='rt rmeta'>replying to a message</span></div>")
        raw = m.content or ""
        names = _mention_names(m)
        text_html = render_content(raw, guild, names)
        # Discord shows a message that's only custom emoji at jumbo size.
        only_emoji = bool(raw.strip()) and not _TOKEN.sub("", raw).strip() and bool(_EMOJI.search(raw))
        edited = " <span class='edited' title='Edited'>(edited)</span>" if getattr(m, "edited_at", None) else ""
        text = f"<div class='text{' jumbo' if only_emoji else ''}'>{text_html}{edited}</div>" if text_html else ""
        stickers = []
        for s in getattr(m, "stickers", []) or []:
            url = getattr(s, "url", None)
            if url:
                stickers.append(f"<img class='sticker' src='{esc(url)}' "
                                f"alt='{esc(getattr(s, 'name', 'sticker'))}' loading='lazy'>")
        atts = [self._attachment_html(a) for a in m.attachments]
        embeds = [self._embed_html(e, guild, names) for e in m.embeds]
        embeds = [h for h in embeds if h]
        link_media = self._media_in_text(raw, self._media_urls_shown(m))
        components_html = self._components_html(getattr(m, "components", []) or [], guild, names)
        forward_html = self._forward_html(m, guild)
        reactions = self._reactions_bar(m)
        body = text
        if (not text and not stickers and not m.attachments and not m.embeds
                and not components_html and not forward_html):
            body = "<div class='text empty'>(no text content)</div>"
        profile = f"/g/{getattr(guild, 'id', 0)}/u/{author.id}"
        head = ("" if same else
                f"<div class='head'><a class='name' href='{profile}'{name_style}>{esc(author.display_name)}{app}</a>"
                f"<time class='ts' data-ts='{ts}'></time></div>")

        av = (f"<div class='av'><time class='gts' data-ts='{ts}'></time></div>" if same else
              f"<a class='av' href='{profile}'><img src='{esc(avatar)}' alt='' loading='lazy'></a>")
        where = getattr(guild, "id", None) or "@me"
        link = f"https://discord.com/channels/{where}/{getattr(getattr(m, 'channel', None), 'id', 0)}/{m.id}"
        acts = (f"<div class='acts' data-name='{esc(author.display_name)}'>"
                "<button type='button' data-act='reply' title='Reply as SYKE'>↩</button>"
                "<button type='button' data-act='copy' title='Copy text'>⧉</button>"
                "<button type='button' data-act='id' title='Copy message ID'>#</button>"
                f"<a href='{esc(link)}' target='_blank' rel='noopener' title='Open in Discord'>↗</a></div>")
        return (f"<div class='m{' grouped' if same else ''}' data-mid='{m.id}' data-uid='{author.id}'>{av}{acts}"
                f"<div class='content'>{reply}{head}{body}{''.join(stickers)}"
                f"{''.join(atts)}{''.join(embeds)}{''.join(link_media)}"
                f"{components_html}{forward_html}{reactions}</div></div>")

    def _from_cache(self, channel_id: int) -> list | None:
        """The newest page from discord.py's message cache, if it holds a full page for this channel.

        Everything the gateway delivered since SYKE started is cached in order, so the newest cached messages
        of a channel are its newest messages, with no gaps."""
        cached = getattr(self.bot, "cached_messages", None)
        if not cached:
            return None
        mine = [m for m in cached if getattr(getattr(m, "channel", None), "id", None) == channel_id]
        if len(mine) < MESSAGES_SHOWN:
            return None
        return sorted(mine, key=lambda m: m.id)[-MESSAGES_SHOWN:]

    async def _messages_html(self, channel, before: int | None = None, around: int | None = None,
                             after: int | None = None) -> str:
        if not channel.permissions_for(channel.guild.me).read_message_history:
            if before is not None:
                return ""  # Can't page a channel we can't read.
            stored = self.bot.storage.corpus(channel.guild.id)[:STORED_PREVIEW]
            if not stored:
                return "<div class='dc-empty'>SYKE can't read this channel and has nothing stored from it.</div>"
            rows = ["<div class='note'>SYKE can't read live history here — showing stored messages for the server.</div>"]
            for author_id, content in stored:
                rows.append(f"<div class='m'><div class='av'></div><div class='content'>"
                            f"<div class='head'><span class='name'>user {author_id}</span></div>"
                            f"<div class='text'>{esc(content)}</div></div></div>")
            return "".join(rows)
        collected = None
        if before is None and around is None and after is None:
            collected = self._from_cache(channel.id)        # no API call when SYKE already saw the latest page
        if collected is None:
            kwargs = {"limit": MESSAGES_SHOWN}
            if around is not None:
                kwargs["around"] = discord.Object(id=around)   # Discord-style "jump to" window
            elif before is not None:
                kwargs["before"] = discord.Object(id=before)
            elif after is not None:
                kwargs["after"] = discord.Object(id=after)
            try:
                collected = [m async for m in channel.history(**kwargs)]
            except discord.HTTPException:
                return "" if (before or after) is not None else \
                    "<div class='note err'>Couldn't read live history just now.</div>"
            collected.sort(key=lambda m: m.id)
        if after is not None:
            return "".join(self._one_message(m, None, {}, set()) for m in collected)
        if not collected:
            return "" if before is not None else "<div class='dc-empty'>No messages yet.</div>"
        refs, deleted = await self._resolve_refs(channel, collected)
        html = []
        prev = None
        for m in collected:
            html.append(self._one_message(m, prev, refs, deleted))
            prev = m
        return "".join(html)

    async def _resolve_refs(self, channel, messages: list) -> dict:
        """Map referenced-message id -> Message for replies on this page.

        Prefers messages already in this batch and the payload's resolved
        reference; fetches anything still missing, capped so a page of replies
        can't spray the API."""
        refs: dict[int, discord.Message] = {}
        deleted: set[int] = set()
        by_id = {m.id: m for m in messages}
        need: list[int] = []
        for m in messages:
            ref = getattr(m, "reference", None)
            # Forwards reference their source, not a reply — never resolve them here.
            if ref is None or getattr(getattr(ref, "type", None), "name", "default") == "forward":
                continue
            mid = getattr(ref, "message_id", None)
            if mid is None:
                continue
            resolved = getattr(ref, "resolved", None)
            if self._is_message(resolved):
                refs[mid] = resolved
            elif mid in by_id:
                refs[mid] = by_id[mid]
            else:
                need.append(mid)
        budget = 15
        for mid in need:
            if budget <= 0:
                break
            budget -= 1
            try:
                refs[mid] = await channel.fetch_message(mid)
            except discord.NotFound:
                deleted.add(mid)  # confirmed gone
            except discord.HTTPException:
                pass  # couldn't load (no access / budget) — show a neutral stub, not "deleted"
        return refs, deleted

    async def search_suggest(self, request: web.Request) -> web.Response:
        """Autocomplete for the search box: people for from:/mentions:, channels for in:. Returns JSON
        `{items:[{value,label,sub,icon}]}` where `value` is the token to insert (quoted if it has a space)."""
        if self._user(request) is None:
            raise web.HTTPForbidden()
        guild = self._guild_or_404(request)
        kind = (request.query.get("f") or "").lower()
        q = (request.query.get("q") or "").strip()
        items: list[dict] = []
        if kind in ("from", "mentions"):
            rows = await asyncio.to_thread(self.bot.storage.authors_matching, guild.id, q, 8)
            for aid, name, n in rows:
                nm = name or f"user {aid}"
                member = guild.get_member(aid) if hasattr(guild, "get_member") else None
                icon = getattr(getattr(member, "display_avatar", None), "url", None) if member else None
                items.append({"value": _filter_value(kind, aid), "label": nm,
                              "sub": f"{n} message{'s' if n != 1 else ''}", "icon": icon})
        elif kind == "in":
            ql = q.lstrip("#").lower()
            chans = [c for c in getattr(guild, "text_channels", [])
                     if (not ql or ql in c.name.lower())
                     and c.permissions_for(guild.me).read_message_history]
            chans.sort(key=lambda c: (ql not in c.name.lower()[:len(ql)] if ql else False,
                                      getattr(c, "position", 0)))
            for c in chans[:8]:
                items.append({"value": f"in:<#{c.id}>", "label": f"#{c.name}", "sub": "", "icon": None})
        return web.json_response({"items": items})

    async def channel(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        channel = self._channel_or_404(request, guild)
        can_send = channel.permissions_for(guild.me).send_messages
        sidebar = self._sidebar(guild, channel.id)
        query = (request.query.get("q") or "").strip()
        searching = bool(query)
        to_raw = request.query.get("to")
        jump_to = int(to_raw) if to_raw and to_raw.isdigit() else None
        if searching:
            here = request.query.get("here") == "1"
            newest = request.query.get("sort") != "old"
            skip_raw = request.query.get("skip") or ""
            skip = int(skip_raw) if skip_raw.isdigit() else 0
            messages = await self._search_html(guild, channel, query, here=here, newest=newest, skip=skip)
        else:
            messages = await self._messages_html(channel, around=jump_to)
        csrf = self._hidden_csrf(user[0])
        head = self._channel_header(guild, channel, "chat", query, here=request.query.get("here") == "1")
        if can_send:
            inp = (f"<form class='dc-input' id='sayform' method='post' action='/g/{guild.id}/c/{channel.id}/say'>{csrf}"
                   "<input type='hidden' name='reply_to' value=''>"
                   "<div class='replybar' id='replybar' hidden>Replying to <b></b>"
                   "<label title='Ping them, like Discord does by default'><input type='checkbox' name='ping' "
                   "value='1' checked> @mention</label>"
                   "<button class='x' type='button' title='Cancel reply' onclick=\"var f=this.form;"
                   "f.reply_to.value='';this.parentNode.hidden=true;\">×</button></div>"
                   f"<textarea name='content' rows='2' maxlength='2000' required "
                   f"placeholder='Message #{esc(channel.name)} as SYKE…'></textarea>"
                   f"<div class='ir'><span class='muted'>Posts as SYKE</span>"
                   f"<button class='btn brand'>Send</button></div></form>")
        else:
            inp = ("<div class='dc-input'><div class='note'>SYKE can't send messages in this channel.</div></div>"
                   "<style>.m .acts [data-act=reply]{display:none;}</style>")
        flash_html = flash(request)
        members = self._member_list(guild)
        body = (
            f"<div class='dc'>{sidebar}"
            "<div class='dc-backdrop' onclick=\"this.closest('.dc').classList.remove('show-side')\"></div>"
            f"<div class='dc-main'>{head}"
            f"<div class='dc-msgs' id='messages'>{flash_html}{messages}</div>"
            "<div class='jumpwrap'><button id='jumpnow' class='jumpnow' type='button' hidden>Jump to present</button></div>"
            f"{inp}</div>{members}</div>"
            "<script>" + CHAT_JS +
            "var pane=document.getElementById('messages');"
            # A string: Discord IDs are bigger than JavaScript numbers can hold exactly.
            f"var JUMP={chr(39) + str(jump_to) + chr(39) if jump_to else 'null'};"
            "function bot(){return pane.scrollHeight-pane.scrollTop-pane.clientHeight<100;}"
            "stamp(document);"
            # Click a reply preview to jump to the message it answers.
            "function jumpTo(id){var t=pane.querySelector(\".m[data-mid='\"+id+\"']\");"
            "if(!t)return false;t.scrollIntoView({block:'center'});"
            "t.classList.remove('flash');void t.offsetWidth;t.classList.add('flash');return true;}"
            "pane.addEventListener('click',function(e){var r=e.target.closest('.reply[data-jump]');if(!r)return;"
            "var id=r.dataset.jump;if(jumpTo(id))return;"
            # Not on this page — reopen the channel centred on that message, in-dashboard.
            "location.href=location.pathname+'?to='+id;});"
            # Click a reaction to see who reacted (toggles a panel under the message).
            "pane.addEventListener('click',async function(e){var b=e.target.closest('.rx');if(!b)return;"
            "var m=b.closest('.m'),wrap=b.closest('.rxs');if(!m||!wrap)return;"
            "var ex=wrap.querySelector('.rx-panel');if(ex){ex.remove();return;}"
            "var d=document.createElement('div');d.className='rx-panel';d.textContent='…';wrap.appendChild(d);"
            "try{var r=await fetch(location.pathname+'/m/'+m.dataset.mid+'/reactions');"
            "d.innerHTML=r.ok?await r.text():'<div class=rxp-empty>Could not load.</div>';}"
            "catch(err){d.innerHTML='<div class=rxp-empty>Could not load.</div>';}});"
            + ("" if searching else
               "if(JUMP){setTimeout(function(){if(!jumpTo(JUMP)){pane.scrollTop=pane.scrollHeight;return;}"
               # Images above it load after the jump and push it down: re-centre while they settle.
               "var t=pane.querySelector(\".m[data-mid='\"+JUMP+\"']\"),n=0,moved=false;"
               "pane.addEventListener('wheel',function(){moved=true;},{once:true});"
               "pane.addEventListener('touchstart',function(){moved=true;},{once:true});"
               "var iv=setInterval(function(){if(moved||++n>12){clearInterval(iv);return;}"
               "var r=t.getBoundingClientRect(),p=pane.getBoundingClientRect();"
               "if(r.bottom<p.top+40||r.top>p.bottom-40)t.scrollIntoView({block:'center'});},250);},60);}"
               "else{pane.scrollTop=pane.scrollHeight;}"
               # Live updates over a WebSocket — instant, no flicker, like a real client.
               "function nodeOf(h){var t=document.createElement('div');t.innerHTML=h;return t.firstElementChild;}"
               "var jb=document.getElementById('jumpnow'),unseen=0;"
               "function jumpLabel(){jb.textContent=unseen?unseen+' new message'+(unseen>1?'s':'')+' · Jump to present'"
               ":'Jump to present';}"
               "jb.onclick=function(){if(JUMP){location.href=location.pathname;return;}"
               "pane.scrollTop=pane.scrollHeight;unseen=0;jb.hidden=true;};"
               "pane.addEventListener('scroll',function(){var far=pane.scrollHeight-pane.scrollTop-pane.clientHeight;"
               "if(far<100&&!JUMP){unseen=0;jb.hidden=true;}else if(far>600||JUMP){jumpLabel();jb.hidden=false;}});"
               "function append(h){var b=bot(),n=nodeOf(h);if(!n)return;"
               "if(pane.querySelector(\".m[data-mid='\"+n.dataset.mid+\"']\"))return;"
               "pane.appendChild(n);stamp(n);if(b&&!JUMP)pane.scrollTop=pane.scrollHeight;"
               "else{unseen++;jumpLabel();jb.hidden=false;}}"
               "function mOf(id){return pane.querySelector(\".m[data-mid='\"+id+\"']\");}"
               # Edits keep what it said before, one click away.
               "function editM(id,h,was){var e=mOf(id),n=nodeOf(h);if(!e||!n)return;"
               "var hist=e.querySelector('.hist'),t=e.querySelector('.text');"
               "var old=(was!==undefined&&was!==null)?document.createTextNode(was).textContent:(t?t.innerText.replace(/ ?\\(edited\\)$/,''):'');"
               "var box=hist||document.createElement('details');box.className='hist';"
               "if(!hist)box.innerHTML='<summary>edit history</summary>';"
               "var row=document.createElement('div');row.className='hv';row.textContent=old||'(no text)';box.appendChild(row);"
               "var c=n.querySelector('.content');if(c&&old)c.appendChild(box);"
               "if(e.classList.contains('grouped')){n.classList.add('grouped');var hd=n.querySelector('.head');if(hd)hd.remove();}"
               "e.replaceWith(n);stamp(n);}"
               # Deleted messages stay on screen, marked, unless 'Hide deleted' is on.
               "function delM(id){var e=mOf(id);if(!e)return;e.classList.add('deleted');"
               "if(!e.querySelector('.delt')){var b=document.createElement('span');b.className='delt';"
               "b.textContent='deleted '+new Date().toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});"
               "var c=e.querySelector('.content');if(c)c.insertBefore(b,c.firstChild);}}"
               "function rxM(id,h){var e=mOf(id);if(!e)return;var c=e.querySelector('.content'),o=e.querySelector('.rxs'),"
               "n=nodeOf(h);if(!c||!n)return;if(o){var p=o.querySelector('.rx-panel');o.replaceWith(n);"
               "if(p)n.appendChild(p);}else c.appendChild(n);n.classList.add('pulse');}"
               "var hideDel=false;try{hideDel=localStorage.getItem('syke.hideDeleted')==='1';}catch(e){}"
               "function applyHide(){document.body.classList.toggle('hide-deleted',hideDel);"
               "var b=document.getElementById('hidedel');if(b)b.textContent=hideDel?'Show deleted':'Hide deleted';}"
               "applyHide();var hd=document.getElementById('hidedel');if(hd)hd.onclick=function(){hideDel=!hideDel;"
               "try{localStorage.setItem('syke.hideDeleted',hideDel?'1':'0');}catch(e){}applyHide();};"
               "var ws,pt;"
               # Fallback while the socket is down: fetch only what's newer than the last message shown.
               "function poll(){if(pt)return;pt=setInterval(async function(){if(document.hidden)return;"
               "var all=pane.querySelectorAll('.m[data-mid]'),last=all.length?all[all.length-1].dataset.mid:null;"
               "try{var r=await fetch(location.pathname+'/messages'+(last?'?after='+last:''));if(!r.ok)return;"
               "var h=await r.text();var t=document.createElement('div');t.innerHTML=h;"
               "Array.from(t.children).forEach(function(n){if(n.dataset&&n.dataset.mid)append(n.outerHTML);});}"
               "catch(e){}},5000);}"
               "function nopoll(){if(pt){clearInterval(pt);pt=null;}}"
               "function connect(){try{ws=new WebSocket((location.protocol==='https:'?'wss://':'ws://')"
               "+location.host+location.pathname+'/ws');}catch(e){poll();return;}"
               "function dot(on){var d=document.getElementById('live-dot');if(d){d.classList.toggle('on',on);"
               "d.title=on?'Live':'Reconnecting… (checking every 5s)';}}"
               "ws.onopen=function(){nopoll();dot(true);};"
               "ws.onmessage=function(ev){var d;try{d=JSON.parse(ev.data);}catch(e){return;}"
               "if(d.t==='new')append(d.html);else if(d.t==='edit')editM(d.mid,d.html,d.before);"
               "else if(d.t==='del')delM(d.mid);else if(d.t==='rx')rxM(d.mid,d.html);};"
               "ws.onclose=function(){dot(false);poll();setTimeout(connect,4000);};"
               "ws.onerror=function(){try{ws.close();}catch(e){}};}"
               "connect();"
               # Scroll up to load older history, Discord-style, keeping your place.
               "var loading=false,noMore=false;"
               "async function older(){if(loading||noMore)return;var f=pane.querySelector('.m[data-mid]');if(!f)return;"
               "loading=true;try{var r=await fetch(location.pathname+'/messages?before='+f.dataset.mid);"
               "if(r.ok){var h=await r.text();if(h.indexOf('data-mid')===-1){noMore=true;}else{"
               "var before=pane.scrollHeight;f.insertAdjacentHTML('beforebegin',h);stamp(pane);"
               "pane.scrollTop+=pane.scrollHeight-before;}}}catch(e){}loading=false;}"
               "pane.addEventListener('scroll',function(){if(pane.scrollTop<150)older();});")
            + SIDEBAR_JS + LIGHTBOX_JS +
            "</script>"
        )
        return layout(f"#{channel.name}", body, user=user, wide=True)

    def _member_list(self, guild: discord.Guild, limit: int = 200) -> str:
        """Right-hand member column, grouped by top role, Discord-style. Best-effort from cache."""
        raw = getattr(guild, "members", [])
        members = [m for m in (raw.values() if isinstance(raw, dict) else raw) if m is not None]
        if not members:
            return "<div class='dc-members'><div class='mcat'>Members</div>" \
                   "<div class='muted' style='padding:6px 8px'>Member list needs the Server Members intent.</div></div>"
        members = sorted(members, key=lambda m: (-_role_pos(m), (m.display_name or "").lower()))[:limit]
        groups: dict[str, list] = {}
        order: list[str] = []
        for m in members:
            role = getattr(m, "top_role", None)
            label = role.name if role is not None and not role.is_default() else "Members"
            if label not in groups:
                groups[label] = []
                order.append(label)
            groups[label].append(m)
        rows = ["<div class='dc-members'>"]       # one header per group, like Discord (no total above them)
        for label in order:
            rows.append(f"<div class='mcat'>{esc(label)} — {len(groups[label])}</div>")
            for m in groups[label]:
                avatar = getattr(getattr(m, "display_avatar", None), "url", "")
                colour = getattr(getattr(m, "colour", None), "value", 0)
                style = f" style='color:#{colour:06x}'" if colour else ""
                bot = "<span class='mbot'>APP</span>" if getattr(m, "bot", False) else ""
                rows.append(f"<a class='mrow' href='/g/{guild.id}/u/{m.id}'>"
                            f"<img src='{esc(avatar)}' alt='' loading='lazy'>"
                            f"<span class='mn'{style}>{esc(m.display_name)}{bot}</span></a>")
        rows.append("</div>")
        return "".join(rows)

    async def member_profile(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        try:
            uid = int(request.match_info["uid"])
        except ValueError:
            raise web.HTTPNotFound(text="bad user id")
        member = guild.get_member(uid)
        if member is None:
            with contextlib.suppress(discord.HTTPException):
                member = await guild.fetch_member(uid)
        body = self._profile_body(guild, uid, member, user[0])
        name = getattr(member, "display_name", None) or f"User {uid}"
        return layout(name, body, user=user)

    async def alt_scan(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        return layout(f"Alt scan · {guild.name}", self._alts_body(guild), user=user)

    def _dm_channels(self) -> list:
        """DM channels the bot currently has open (cached this session)."""
        out = []
        for ch in getattr(self.bot, "private_channels", []) or []:
            if getattr(ch, "recipient", None) is not None and hasattr(ch, "history"):
                out.append(ch)
        out.sort(key=lambda c: (getattr(c.recipient, "name", "") or "").lower())
        return out

    async def dms_page(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        # SYKE's own list (kept across restarts) plus anything Discord has open right now
        rows = {uid: (name, last, count) for uid, name, _, last, count in self.bot.storage.dm_contacts()}
        for ch in self._dm_channels():
            u = ch.recipient
            rows.setdefault(u.id, (getattr(u, "global_name", None) or getattr(u, "name", ""), 0, 0))
        cards = []
        for uid, (stored, last, count) in sorted(rows.items(), key=lambda kv: -kv[1][1]):
            u = self.bot.get_user(uid)
            av = getattr(getattr(u, "display_avatar", None), "url", "") if u else ""
            name = (getattr(u, "global_name", None) or getattr(u, "name", None) if u else None) or stored or f"User {uid}"
            handle = f"@{esc(getattr(u, 'name', ''))} · " if u else ""
            when = (f" · last <time data-ts='{int(last)}'></time>" if last else "")
            seen = f" · {count:,} message{'s' * (count != 1)}" if count else ""
            img = f"<img src='{esc(av)}' alt='' loading='lazy'>" if av else "<div class='dmav'>💬</div>"
            flag = "<span class='dmflag' title='On the blacklist: SYKE ignores them'>blacklisted</span>" \
                if blacklist.is_blocked(uid) else ""
            cards.append(f"<a class='dmcard' href='/dm/{uid}' data-k='{esc((name + ' ' + str(uid) + ' ' + getattr(u, 'name', '')).lower())}'>{img}"
                         f"<div><div class='dmn'>{esc(name)}{flag}</div>"
                         f"<div class='muted'>{handle}{uid}{seen}{when}</div></div></a>")
        body = (
            "<div class='prof'><h1>💬 Direct messages</h1>"
            f"<p class='muted'>Every DM conversation with SYKE: {len(rows):,} people. SYKE keeps this list itself, "
            "because Discord doesn't let bots list their DMs: anyone who DMs him (or gets a DM from him) shows up "
            "here.</p>"
            + ("<input id='dmfind' class='dmfind' type='search' autocomplete='off' "
               "placeholder='Filter by name, @username or ID'>" if len(cards) > 6 else "")
            + (f"<div class='dmgrid' id='dmgrid'>{''.join(cards)}</div>" if cards
               else "<div class='note'>No DM conversations yet.</div>")
            + "<script>" + CHAT_JS +
              "stamp(document);var f=document.getElementById('dmfind');if(f)f.oninput=function(){var q=f.value.trim()"
              ".toLowerCase().replace(/^@/,'');document.querySelectorAll('#dmgrid .dmcard').forEach(function(c){"
              "c.style.display=c.dataset.k.indexOf(q)>-1?'':'none';});};</script></div>"
        )
        return layout("Direct messages", body, user=user)

    async def _dm_channel(self, request: web.Request):
        """The DM channel with /dm/{uid}'s user, opening it if this session hasn't yet."""
        if self._user(request) is None:
            raise web.HTTPFound("/login")
        try:
            uid = int(request.match_info["uid"])
        except ValueError:
            raise web.HTTPNotFound(text="bad user id")
        channel = next((c for c in self._dm_channels() if c.recipient.id == uid), None)
        if channel is None:   # not open this session: open it (reading history works for any past DM)
            with contextlib.suppress(discord.HTTPException):
                member = self.bot.get_user(uid) or await self.bot.fetch_user(uid)
                channel = member.dm_channel or await member.create_dm()
        if channel is None:
            raise web.HTTPNotFound(text="No DM with that user")
        return channel

    async def dm_view(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        channel = await self._dm_channel(request)
        uid = channel.recipient.id
        u = channel.recipient
        name = getattr(u, "global_name", None) or getattr(u, "name", None) or f"User {uid}"
        av = getattr(getattr(u, "display_avatar", None), "url", "")
        messages = await self._dm_messages_html(channel)
        body = (
            f"<div class='dmhead'><a class='btn sm' href='/dms'>← DMs</a>"
            f"<img src='{esc(av)}' alt=''><div><div class='dmn'>{esc(name)}</div>"
            f"<div class='muted'>@{esc(getattr(u, 'name', ''))} · {uid}</div></div></div>"
            "<div class='dm-wrap'>"
            f"<div class='dc-msgs dm-pane' id='messages'>{messages}</div>"
            "<div class='jumpwrap'><button id='jumpnow' class='jumpnow' type='button' hidden>Jump to present</button>"
            "</div></div>"
            "<style>.m .acts [data-act=reply]{display:none;}</style>"
            "<script>" + CHAT_JS + DM_JS + LIGHTBOX_JS + "</script>"
        )
        return layout(f"DM · {name}", body, user=user, wide=True)

    async def _dm_messages_html(self, channel, before: int | None = None, after: int | None = None) -> str:
        """A page of a DM: the newest, older than `before` (scroll-back) or newer than `after` (live)."""
        kwargs = {"limit": MESSAGES_SHOWN}
        if before is not None:
            kwargs["before"] = discord.Object(id=before)
        elif after is not None:
            kwargs["after"] = discord.Object(id=after)
        try:
            msgs = [m async for m in channel.history(**kwargs)]
        except (discord.HTTPException, AttributeError):
            return "" if (before or after) is not None else \
                "<div class='dc-empty'>Couldn't load this conversation.</div>"
        msgs.sort(key=lambda m: m.id)
        if not msgs:
            return "" if (before or after) is not None else "<div class='dc-empty'>No messages in this DM.</div>"
        refs, deleted = await self._resolve_refs(channel, msgs)
        html, prev = [], None
        for m in msgs:
            html.append(self._one_message(m, prev, refs, deleted))
            prev = m
        return "".join(html)

    async def dm_messages(self, request: web.Request) -> web.Response:
        """Older (?before=) or newer (?after=) messages of a DM, as HTML for the DM view."""
        channel = await self._dm_channel(request)

        def num(key):
            raw = request.query.get(key) or ""
            return int(raw) if raw.isdigit() else None
        before, after = num("before"), num("after")
        if before is None and after is None:
            raise web.HTTPBadRequest(text="before or after")
        return web.Response(text=await self._dm_messages_html(channel, before=before, after=after),
                            content_type="text/html")

    async def memory_page(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        voice = await self.bot.server_voice(guild.id)
        return layout(f"SYKE's memory · {guild.name}",
                      self._memory_body(guild, voice, user[0], request), user=user)

    def _archive_section(self, guild: discord.Guild, csrf: str) -> str:
        from . import memory_archive as arc
        info = arc.stats(self.bot.storage, guild.id)
        span = ""
        if info["first"]:
            first = datetime.fromtimestamp(info["first"], timezone.utc).strftime("%d %b %Y")
            last = datetime.fromtimestamp(info["last"], timezone.utc).strftime("%d %b %Y")
            span = f" · {first} → {last}"
        rows = "".join(
            f"<li><a href='/g/{guild.id}/memory/export/{esc(name)}'>{esc(name)}</a> "
            f"<span class='muted'>{arc.human_size(size)} · "
            f"{datetime.fromtimestamp(modified, timezone.utc).strftime('%d %b %Y %H:%M')} UTC</span></li>"
            for name, size, modified in arc.list_exports(self.settings.db_path, guild.id)[:20])
        files = f"<ul>{rows}</ul>" if rows else "<div class='note'>No exports yet.</div>"
        return ("<div class='prof-sec'><h3>📦 Archive</h3>"
                f"<p class='muted'>{info['messages']:,} messages from {info['authors']:,} members in "
                f"{info['channels']:,} channels{span}. Export them to a file you can download and keep "
                "(gzip JSON lines). Import a file back with <code>memory import</code> in Discord.</p>"
                f"<form method='post' action='/g/{guild.id}/memory/export'>{csrf}"
                "<button>Export memory now</button></form>"
                f"{files}</div>")

    def _memory_body(self, guild: discord.Guild, voice, user_id: int, request) -> str:
        csrf = self._hidden_csrf(user_id)

        def rm(kind: str, value: str) -> str:
            # A small ✕ overlay that drops this item from memory for good.
            return (f"<form method='post' action='/g/{guild.id}/memory/remove' class='rm'>{csrf}"
                    f"<input type='hidden' name='kind' value='{kind}'>"
                    f"<input type='hidden' name='value' value='{esc(value)}'>"
                    "<button class='rmx' title='Remove from memory' "
                    "onclick='return confirm(\"Remove this from SYKE\\u2019s memory?\")'>✕</button></form>")

        secs = [f"<div class='muted'><a href='/g/{guild.id}'>← {esc(guild.name)}</a></div>"
                "<h1>🧠 What SYKE remembers here</h1>"
                "<p class='muted'>The GIFs and stickers SYKE has picked up from this server — what it can drop "
                "into a yap. Hit ✕ on any tile to make SYKE forget it.</p>"
                + flash(request)]
        secs.append(self._archive_section(guild, csrf))
        # GIFs mined from chat — frozen posters, click to open.
        gifs = self.bot.remembered_gifs(guild.id, voice)[:60]
        if gifs:
            def gif_tile(g: str) -> str:
                img = gif_image_url(g)
                data_img = f" data-img='{esc(img)}'" if img else ""
                return ("<div class='tile-wrap'>"
                        f"<a class='tile gif' href='{esc(g)}' target='_blank' rel='noreferrer' "
                        f"data-gif='{esc(g)}'{data_img}>"
                        f"<canvas></canvas><span class='giflabel'>{esc(gif_label(g))}</span>"
                        f"<span class='gifbadge'>GIF</span></a>" + rm('gif', g) + "</div>")
            tiles = "".join(gif_tile(g) for g in gifs)
            secs.append(f"<div class='prof-sec'><h3>GIFs ({len(gifs)})</h3>"
                        f"<div class='media-grid mem'>{tiles}</div></div>")
        else:
            secs.append("<div class='prof-sec'><h3>GIFs</h3><div class='note'>No GIFs remembered yet — "
                        "SYKE picks these up as people post them.</div></div>")
        # Stickers SYKE can repost: the server's own sticker set, minus removed ones.
        blocked = self.bot.blocked_stickers(guild.id)
        stickers = [s for s in (getattr(guild, "stickers", []) or []) if s.id not in blocked]
        if stickers:
            st = "".join(
                "<div class='tile-wrap'>"
                f"<a class='tile' href='{esc(getattr(s, 'url', ''))}' target='_blank' rel='noreferrer'>"
                f"<img src='{esc(getattr(s, 'url', ''))}' loading='lazy' alt='{esc(getattr(s, 'name', ''))}'>"
                f"<span class='cap'>{esc(getattr(s, 'name', ''))}</span></a>{rm('sticker', str(s.id))}</div>"
                for s in stickers)
            secs.append(f"<div class='prof-sec'><h3>Stickers ({len(stickers)})</h3>"
                        f"<div class='media-grid mem'>{st}</div></div>")
        else:
            secs.append("<div class='prof-sec'><h3>Stickers</h3>"
                        "<div class='note'>No stickers for SYKE to use.</div></div>")
        body = ("<div class='prof'>" + "".join(secs) + "</div>"
                "<script>document.querySelectorAll('.tile.gif').forEach(function(a){"
                "var c=a.querySelector('canvas'),lab=a.querySelector('.giflabel'),src=a.dataset.img;"
                # No direct image (e.g. a tenor.com/view page link) -> keep the readable label.
                "if(!src){if(c)c.style.display='none';return;}"
                "var img=new Image();img.onload=function(){c.width=img.naturalWidth||300;"
                "c.height=img.naturalHeight||300;try{c.getContext('2d').drawImage(img,0,0,c.width,c.height);"
                "if(lab)lab.style.display='none';}catch(e){}};"
                "img.onerror=function(){if(c)c.style.display='none';};img.src=src;});</script>")
        return body

    async def memory_remove(self, request: web.Request) -> web.Response:
        guild, data, _ = await self._post_guild(request)
        back = f"/g/{guild.id}/memory"
        kind = (data.get("kind") or "").strip()
        value = (data.get("value") or "").strip()
        if kind == "gif" and value:
            self.bot.block_memory(guild.id, gif=value)
            raise self._redirect(back, ok="GIF removed from memory.")
        if kind == "sticker" and value.isdigit():
            self.bot.block_memory(guild.id, sticker=int(value))
            raise self._redirect(back, ok="Sticker removed from memory.")
        raise self._redirect(back, err="Nothing to remove.")

    async def memory_export(self, request: web.Request) -> web.Response:
        from . import memory_archive as arc
        guild, _, _ = await self._post_guild(request)
        path, count, size = await asyncio.to_thread(arc.export_guild, self.bot.storage, self.settings.db_path,
                                                    guild.id, guild.name)
        raise self._redirect(f"/g/{guild.id}/memory",
                             ok=f"Exported {count:,} messages ({arc.human_size(size)}). Download it below.")

    async def memory_download(self, request: web.Request) -> web.StreamResponse:
        from . import memory_archive as arc
        if self._user(request) is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        name = request.match_info.get("name", "")
        path = arc.safe_path(self.settings.db_path, name)
        if path is None or not path.name.startswith(f"syke-memory-{guild.id}-"):
            raise web.HTTPNotFound(text="no such export")
        return web.FileResponse(path, headers={"Content-Disposition": f'attachment; filename="{path.name}"',
                                               "Content-Type": "application/gzip"})

    async def strip_page(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        return layout(f"SYKE Inc. · {guild.name}", self._strip_body(guild, request), user=user)

    def _strip_body(self, guild: discord.Guild, request) -> str:
        from .casino_art import emoji_data_uri, tier_for
        from .economy import CONFIG_KEY
        is_open = bool(self.bot.storage.get_config(guild.id, CONFIG_KEY).get("open", True))
        circ = self.bot.storage.econ_circulation(guild.id)
        top = self.bot.storage.econ_top(guild.id, 25)
        CASH, CHIP, BANK_EMOJI = "cash", "chip", "bank"

        def money(n, kind=CASH):
            return f"<img class='ei' src='{emoji_data_uri(kind)}' alt='{kind}'> {int(n):,}"

        state = ("<span style='color:#22C55E'>● OPEN</span>" if is_open
                 else "<span style='color:#F59E0B'>● CLOSED</span>")
        secs = [f"<div class='muted'><a href='/g/{guild.id}'>← {esc(guild.name)}</a></div>",
                "<h1>🏢 SYKE Inc.</h1>",
                f"<p class='muted'>The company is {state} here. "
                f"Admins open or close it in Discord with <code>economy on</code> / <code>off</code>.</p>"]

        # Circulation stat row.
        stats = [("Players", f"{circ['players']:,}"), ("Cash", money(circ['cash'])),
                 ("Chips", money(circ['chips'], CHIP)), ("Banked", money(circ['bank'], BANK_EMOJI)),
                 ("In circulation", money(circ['cash'] + circ['chips'] + circ['bank']))]
        cards = "".join(f"<div class='stat'><div class='statn'>{v}</div>"
                        f"<div class='statl'>{esc(label)}</div></div>" for label, v in stats)
        secs.append(f"<div class='statrow'>{cards}</div>")

        # The SYKE 500.
        if top:
            rows = []
            medals = ["🥇", "🥈", "🥉"]
            for i, r in enumerate(top):
                m = guild.get_member(r["user_id"])
                name = getattr(m, "display_name", None) or f"user {r['user_id']}"
                av = getattr(getattr(m, "display_avatar", None), "url", "")
                rank = medals[i] if i < 3 else f"#{i + 1}"
                rows.append(
                    f"<a class='richrow' href='/g/{guild.id}/u/{r['user_id']}'>"
                    f"<span class='rank'>{rank}</span>"
                    f"<img src='{esc(av)}' alt='' loading='lazy'>"
                    f"<span class='rname'>{esc(name)} <span class='tier'>{tier_for(r['net'])[0]}</span></span>"
                    f"<span class='rnet'>{money(r['net'])}</span>"
                    f"<span class='rsub'>{money(r['cash'])} · {money(r['chips'], CHIP)} · "
                    f"{money(r['bank'], BANK_EMOJI)}</span></a>")
            secs.append("<h2>The SYKE 500</h2>"
                        f"<div class='richlist'>{''.join(rows)}</div>")
        else:
            secs.append("<div class='note'>No wallets yet — once people run <code>daily</code> or "
                        "<code>work</code>, they'll show up here.</div>")
        return "<div class='prof'>" + "".join(secs) + "</div>" + STRIP_CSS

    async def announce_page(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        return layout(f"Announce · {guild.name}", self._announce_body(guild, user[0], request), user=user)

    def _announce_body(self, guild: discord.Guild, user_id: int, request: web.Request) -> str:
        csrf = self._hidden_csrf(user_id)
        opts = []
        for ch in getattr(guild, "text_channels", []) or []:
            if ch.permissions_for(guild.me).send_messages:
                opts.append(f"<option value='{ch.id}'>#{esc(ch.name)}</option>")
        channels = "".join(opts) or "<option disabled>No channels SYKE can post in</option>"
        return (
            f"<div class='prof'><div class='muted'><a href='/g/{guild.id}'>← {esc(guild.name)}</a></div>"
            "<h1>📣 Announce new features</h1>"
            "<p class='muted'>Posts a compact embed as SYKE. Edit the copy below; the preview updates live.</p>"
            + flash(request) +
            f"<form method='post' action='/g/{guild.id}/announce' class='ann-form'>{csrf}"
            f"<label>Channel<br><select name='cid' required>{channels}</select></label>"
            f"<label>Title<br><input name='title' id='an-title' maxlength='256' value='{esc(ANNOUNCE_TITLE)}'></label>"
            f"<label>Message<br><textarea name='body' id='an-body' rows='12' maxlength='4000'>{esc(ANNOUNCE_BODY)}</textarea></label>"
            "<button class='btn brand'>Post announcement</button></form>"
            "<h3>Preview</h3>"
            "<div class='emb' style='border-left-color:#FFC738'><div class='emb-main'>"
            "<div class='et' id='pv-title'></div><div class='ed' id='pv-body'></div>"
            "<div class='eft'><span>SYKE • !help</span></div></div></div></div>"
            "<script>var T=document.getElementById('an-title'),B=document.getElementById('an-body'),"
            "pt=document.getElementById('pv-title'),pb=document.getElementById('pv-body');"
            "function esc(s){return s.replace(/[&<>]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;'}[c];});}"
            "function up(){pt.textContent=T.value;"
            "pb.innerHTML=esc(B.value).replace(/\\*\\*(.+?)\\*\\*/g,'<b>$1</b>')"
            ".replace(/`(.+?)`/g,'<code>$1</code>').replace(/\\n/g,'<br>');}"
            "T.addEventListener('input',up);B.addEventListener('input',up);up();</script>"
        )

    async def announce_send(self, request: web.Request) -> web.Response:
        guild, data, _ = await self._post_guild(request)
        back = f"/g/{guild.id}/announce"
        try:
            cid = int((data.get("cid") or "").strip())
        except ValueError:
            raise self._redirect(back, err="Pick a channel.")
        channel = guild.get_channel(cid)
        title = (data.get("title") or "").strip()[:256] or ANNOUNCE_TITLE
        body = (data.get("body") or "").strip()[:4000]
        if channel is None or not hasattr(channel, "send") or not body:
            raise self._redirect(back, err="Nothing to announce, or that channel can't be used.")
        em = discord.Embed(title=title, description=body, colour=discord.Colour.from_str(BRAND),
                           timestamp=datetime.now(timezone.utc))
        em.set_footer(text="SYKE • !help")
        try:
            await channel.send(embed=em, allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
        except discord.HTTPException:
            raise self._redirect(back, err="Discord refused to post that.")
        log.info("Owner posted a feature announcement in %s/#%s", guild.id, getattr(channel, "name", cid))
        raise self._redirect(back, ok="Announcement posted.")

    def _alts_body(self, guild: discord.Guild) -> str:
        now = datetime.now(timezone.utc)
        members = [m for m in getattr(guild, "members", []) or [] if not getattr(m, "bot", False)]

        def card(uid, extra=""):
            m = guild.get_member(uid)
            name = getattr(m, "display_name", None) or f"user {uid}"
            av = getattr(getattr(m, "display_avatar", None), "url", "")
            return (f"<a class='altu' href='/g/{guild.id}/u/{uid}'>"
                    f"<img src='{esc(av)}' alt='' loading='lazy'><span>{esc(name)}</span>"
                    f"{(' <span class=muted>' + extra + '</span>') if extra else ''}</a>")

        secs = [f"<div class='muted'><a href='/g/{guild.id}'>← {esc(guild.name)}</a></div>"
                "<h1>🔎 Alt &amp; raid scan</h1>"
                "<p class='muted'>Heuristics over this server's own member and join data — signals, not proof.</p>"]

        # Youngest accounts (and whether they've set an avatar).
        aged = sorted((m for m in members if getattr(m, "created_at", None)),
                      key=lambda m: m.created_at, reverse=True)[:20]
        young = [m for m in aged if (now - m.created_at).days < 30]
        if young:
            rows = "".join(card(m.id, f"{rough_age(m.created_at, now)} old"
                                 + ("  · no avatar" if getattr(m, "avatar", True) is None else ""))
                           for m in young)
            secs.append(f"<div class='prof-sec'><h3>Newest accounts ({len(young)} under 30 days)</h3>"
                        f"<div class='altgrid'>{rows}</div></div>")

        # Join bursts — many members arriving within a minute of each other.
        joins = self.bot.storage.joins_all(guild.id)
        clusters = join_clusters(joins, window=60, min_size=3)
        if clusters:
            blocks = []
            for cl in clusters[:10]:
                blocks.append(f"<div class='altburst'><div class='muted'>{len(cl)} joined together</div>"
                              f"<div class='altgrid'>{''.join(card(uid) for uid in cl)}</div></div>")
            secs.append(f"<div class='prof-sec'><h3>Join bursts ({len(clusters)})</h3>{''.join(blocks)}</div>")

        # Who's inviting the most members.
        by_inviter: dict[int, list[int]] = defaultdict(list)
        names: dict[int, str] = {}
        for uid, inviter_id, inviter_name, code, kind, _ in joins:
            if inviter_id:
                by_inviter[inviter_id].append(uid)
                names[inviter_id] = inviter_name or f"user {inviter_id}"
        ranked = sorted(by_inviter.items(), key=lambda kv: len(kv[1]), reverse=True)[:12]
        if ranked:
            items = "".join(
                f"<li><a href='/g/{guild.id}/u/{iid}'>{esc(names[iid])}</a> — {len(uids)} member(s)</li>"
                for iid, uids in ranked)
            secs.append(f"<div class='prof-sec'><h3>Top inviters</h3><ul>{items}</ul></div>")

        if len(secs) == 2:  # only the header + intro
            secs.append("<div class='note'>Nothing flagged — no very new accounts, join bursts or invite data yet.</div>")
        return "<div class='prof'>" + "".join(secs) + "</div>"

    def _profile_body(self, guild: discord.Guild, uid: int, member, owner_id: int) -> str:
        storage = self.bot.storage
        count, first, last, stored_name = storage.member_stats(guild.id, uid)
        cases = storage.cases(guild.id, uid)
        now = time.time()
        restrictions = [r for r in storage.restrictions(guild.id, uid) if r[2] is None or r[2] > now]
        name = getattr(member, "display_name", None) or stored_name or f"User {uid}"
        username = getattr(member, "name", None)
        avatar = getattr(getattr(member, "display_avatar", None), "url", "")
        header_img = f"<img src='{esc(avatar)}' alt=''>" if avatar else ""
        roles_html = ""
        if member is not None and hasattr(member, "roles"):
            chips = []
            for r in sorted([r for r in member.roles if not r.is_default()],
                            key=lambda r: r.position, reverse=True):
                colour = r.colour.value or 0x99AAB5
                chips.append(f"<span class='prof-role'><span class='dot' style='background:#{colour:06x}'></span>"
                             f"{esc(r.name)}</span>")
            roles_html = f"<div class='prof-roles'>{''.join(chips)}</div>" if chips else ""
        created = getattr(member, "created_at", None)
        joined = getattr(member, "joined_at", None)
        now_dt = datetime.now(timezone.utc)

        def when(dt):
            return f"<time data-ts='{int(dt.timestamp())}'></time>" if dt else "—"

        stats = [
            ("Stored messages", f"{count:,}"),
            ("Account age", rough_age(created, now_dt)),
            ("In server for", rough_age(joined, now_dt)),
            ("Account made", when(created)),
            ("Joined server", when(joined)),
            ("First seen", when(datetime.fromtimestamp(first, timezone.utc)) if first else "—"),
            ("Last seen", when(datetime.fromtimestamp(last, timezone.utc)) if last else "—"),
            ("Mod cases", str(len(cases))),
        ]
        stat_html = "".join(f"<div class='stat'><div class='k'>{k}</div><div class='v'>{v}</div></div>"
                            for k, v in stats)
        intel_html = self._intel_html(guild, uid, member, created, now_dt)
        activity_html = self._activity_html(guild, uid)
        top = storage.member_top_channels(guild.id, uid)
        chan_html = ""
        if top:
            items = []
            for cid, n in top:
                ch = guild.get_channel(cid)
                where = f"<a href='/g/{guild.id}/c/{cid}'>#{esc(ch.name)}</a>" if ch else f"channel {cid}"
                items.append(f"<li>{where} — {n:,} messages</li>")
            chan_html = f"<div class='prof-sec'><h3>Most active in</h3><ul>{''.join(items)}</ul></div>"
        restr_html = ""
        if restrictions:
            parts = []
            for _, kind, ends, *_ in restrictions:
                parts.append(f"{esc(kind)}" + (f" (ends <time data-ts='{int(ends)}'></time>)" if ends else " (permanent)"))
            restr_html = f"<div class='prof-sec'><h3>Active restrictions</h3><p>{', '.join(parts)}</p></div>"
        hist_html = "<div class='prof-sec'><h3>Moderation history</h3>"
        if cases:
            lines = []
            for number, mod_id, action, reason, duration, created_at in cases[:20]:
                dur = f" · {human_duration(duration)}" if duration else ""
                lines.append(f"<li><code>#{number}</code> <strong>{esc(action)}</strong>{dur} · "
                             f"<time data-ts='{int(created_at)}'></time> by &lt;@{mod_id}&gt; — "
                             f"{esc(reason or 'no reason')}</li>")
            hist_html += f"<ul>{''.join(lines)}</ul>"
            if len(cases) > 20:
                hist_html += f"<p class='muted'>…and {len(cases) - 20} older</p>"
        else:
            hist_html += "<p class='muted'>Clean record.</p>"
        hist_html += "</div>"
        actions = ""
        if member is not None:
            csrf = self._hidden_csrf(owner_id)
            actions = (
                f"<div class='prof-sec'><h3>Actions</h3>"
                f"<form method='post' action='/g/{guild.id}/mod' class='card'>{csrf}"
                f"<input type='hidden' name='user_id' value='{uid}'>"
                f"<div class='row'><select name='action'>"
                f"<option value='timeout'>Timeout</option><option value='warn'>Warn</option>"
                f"<option value='restrict'>Restrict</option><option value='kick'>Kick</option>"
                f"<option value='ban'>Ban</option><option value='untimeout'>Untimeout</option>"
                f"<option value='unrestrict'>Unrestrict</option></select>"
                f"<input name='duration' placeholder='10m (timeout/restrict)' style='max-width:180px'>"
                f"<input name='reason' placeholder='Reason'>"
                f"<button class='btn brand'>Apply</button></div></form></div>"
            )
        gone = "" if member is not None else "<div class='note'>Not in the server right now — showing stored data.</div>"
        handle = f"<div class='prof-user'>@{esc(username)}</div>" if username else ""
        back = f"<div class='muted'><a href='/g/{guild.id}'>← {esc(guild.name)}</a></div>"
        return (
            f"<div class='prof'>{back}{gone}"
            f"<div class='prof-top'>{header_img}<div><div class='prof-name'>{esc(name)}</div>{handle}"
            f"<div class='muted'>ID {uid}</div>{roles_html}</div></div>"
            f"<div class='prof-grid'>{stat_html}</div>{intel_html}{activity_html}{chan_html}{restr_html}{hist_html}{actions}</div>"
            "<script>document.querySelectorAll('time[data-ts]').forEach(function(e){"
            "var d=new Date(+e.dataset.ts*1000);e.textContent=d.toLocaleDateString()+' '+"
            "d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});});</script>"
        )

    def _intel_html(self, guild: discord.Guild, uid: int, member, created, now_dt) -> str:
        """Discord-native intel: new-account flag, badges, perms, booster, invite, shared servers."""
        secs = []
        # Fresh-account warning — a useful alt/raid signal.
        if created is not None and (now_dt - created).days < 14:
            secs.append("<div class='note warn'>⚠ Account is less than 14 days old "
                        f"(created {rough_age(created, now_dt)} ago).</div>")
        flags = []
        pf = getattr(member, "public_flags", None)
        if pf is not None:
            with contextlib.suppress(Exception):
                flags = [BADGE_LABELS.get(f.name, f.name.replace('_', ' ').title()) for f in pf.all()]
        if getattr(member, "bot", False):
            flags.insert(0, "Bot")
        chips = "".join(f"<span class='chip'>{esc(b)}</span>" for b in flags)
        if chips:
            secs.append(f"<div class='prof-sec'><h3>Badges</h3><div class='chips'>{chips}</div></div>")
        # Key permissions in this server.
        perms = getattr(member, "guild_permissions", None)
        if perms is not None:
            held = [label for attr, label in KEY_PERMS if getattr(perms, attr, False)]
            if held:
                pc = "".join(f"<span class='chip perm'>{esc(p)}</span>" for p in held)
                secs.append(f"<div class='prof-sec'><h3>Key permissions</h3><div class='chips'>{pc}</div></div>")
        # Nitro boosting.
        boost = getattr(member, "premium_since", None)
        if boost is not None:
            secs.append(f"<div class='prof-sec'><h3>Boosting since</h3>"
                        f"<p><time data-ts='{int(boost.timestamp())}'></time> "
                        f"({rough_age(boost, now_dt)})</p></div>")
        # Who invited them (from SYKE's invite tracking).
        join = self.bot.storage.join_of(guild.id, uid)
        if join:
            inviter_id, inviter_name, code, kind, _ = join
            if kind == "vanity":
                who = f"vanity invite <code>/{esc(code or '')}</code>"
            elif inviter_id:
                who = f"<a href='/g/{guild.id}/u/{inviter_id}'>{esc(inviter_name or f'user {inviter_id}')}</a>"
                if code:
                    who += f" (<code>{esc(code)}</code>)"
            else:
                who = esc(inviter_name or "unknown")
            secs.append(f"<div class='prof-sec'><h3>Invited by</h3><p>{who}</p></div>")
        # Other servers SYKE shares with them — intel within the bot's own reach.
        mutual = [g for g in self.bot.guilds if g.id != guild.id and g.get_member(uid) is not None]
        if mutual:
            links = ", ".join(f"<a href='/g/{g.id}'>{esc(g.name)}</a>" for g in mutual[:15])
            more = f" +{len(mutual) - 15} more" if len(mutual) > 15 else ""
            secs.append(f"<div class='prof-sec'><h3>Also in ({len(mutual)})</h3><p>{links}{more}</p></div>")
        return "".join(secs)

    def _activity_html(self, guild: discord.Guild, uid: int) -> str:
        """A 24-hour activity heatmap (in the server's timezone) from stored message times."""
        tz = self.bot.tz_for(guild.id)
        hours = hour_histogram(self.bot.storage.member_post_times(guild.id, uid), tz)
        if not any(hours):
            return ""
        peak = peak_window(hours)
        top = max(hours) or 1
        bars = []
        for h in range(24):
            pct = int(round(hours[h] / top * 100))
            bars.append(f"<div class='hb' title='{hours[h]} msgs around {h:02d}:00'>"
                        f"<div class='hbf' style='height:{max(pct, 3)}%'></div><span>{h:02d}</span></div>")
        tzname = getattr(tz, "key", str(tz))
        note = (f"<p class='muted'>Most active around <strong>{peak[0]:02d}:00–{peak[1]:02d}:00</strong> "
                f"({esc(tzname)}).</p>" if peak else "")
        return (f"<div class='prof-sec'><h3>Activity by hour</h3>{note}"
                f"<div class='heat'>{''.join(bars)}</div></div>")

    async def channel_media(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request)
        channel = self._channel_or_404(request, guild)
        sidebar = self._sidebar(guild, channel.id)
        grid = await self._media_html(channel)
        head = self._channel_header(guild, channel, "media")
        body = (
            f"<div class='dc'>{sidebar}"
            "<div class='dc-backdrop' onclick=\"this.closest('.dc').classList.remove('show-side')\"></div>"
            f"<div class='dc-main'>{head}{grid}</div></div>"
            "<script>function fmt(s){var d=new Date(s*1000),n=new Date(),"
            "t=d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}),y=new Date(n.getTime()-864e5);"
            "if(d.toDateString()===n.toDateString())return'Today '+t;"
            "if(d.toDateString()===y.toDateString())return'Yesterday '+t;return d.toLocaleDateString();}"
            "document.querySelectorAll('time[data-ts]').forEach(function(e){e.textContent=fmt(+e.dataset.ts);});"
            # Infinite scroll through the channel's full media history.
            "var G=document.getElementById('mediagrid');"
            # Freeze GIFs: paint the first frame onto each canvas, only when it scrolls into view, so a page full of
            # GIFs never animates (no lag). If a host blocks cross-origin reads, the tile keeps its dark placeholder.
            "var gifObs=new IntersectionObserver(function(es){es.forEach(function(en){if(!en.isIntersecting)return;"
            "var c=en.target;gifObs.unobserve(c);var im=new Image();im.crossOrigin='anonymous';"
            "im.onload=function(){try{c.width=im.naturalWidth||320;c.height=im.naturalHeight||240;"
            "c.getContext('2d').drawImage(im,0,0,c.width,c.height);c.classList.add('painted');}catch(e){}};"
            "im.src=c.dataset.gif;});},{rootMargin:'300px'});"
            "function freezeGifs(root){(root||document).querySelectorAll('canvas.giffreeze:not([data-seen])')"
            ".forEach(function(c){c.setAttribute('data-seen','1');gifObs.observe(c);});}"
            "freezeGifs(document);"
            "function stampIn(el){el.querySelectorAll('time[data-ts]').forEach(function(e){"
            "if(!e.textContent)e.textContent=fmt(+e.dataset.ts);});freezeGifs(el);}"
            "async function more(){if(!G||G.dataset.done==='1'||G.dataset.loading==='1')return;"
            "G.dataset.loading='1';try{"
            "var u=location.pathname+'/page'+(G.dataset.oldest?('?before='+G.dataset.oldest):'');"
            "var r=await fetch(u);var j=await r.json();"
            "if(j.tiles){var t=document.createElement('div');t.innerHTML=j.tiles;"
            "while(t.firstChild){G.appendChild(t.firstChild);}stampIn(G);}"
            "G.dataset.oldest=j.oldest||'';if(j.done||!j.oldest)G.dataset.done='1';"
            "var em=document.getElementById('media-empty');"
            "if(em&&(G.children.length>0||G.dataset.done==='1')){if(G.children.length===0)"
            "em.textContent='No media in this channel.';else em.remove();}"
            "}catch(e){}G.dataset.loading='0';"
            "if(G.dataset.done!=='1'&&(G.children.length===0||G.scrollHeight<=G.clientHeight+40))more();}"
            "if(G){G.addEventListener('scroll',function(){"
            "if(G.scrollHeight-G.scrollTop-G.clientHeight<500)more();});"
            "if(G.dataset.done!=='1'&&(G.children.length===0||G.scrollHeight<=G.clientHeight+40))more();}"
            + SIDEBAR_JS + LIGHTBOX_JS + "</script>"
        )
        return layout(f"#{channel.name} · media", body, user=user, wide=True)

    @staticmethod
    def _is_gif(url: str, ct: str = "") -> bool:
        return ct == "image/gif" or (url or "").split("?")[0].lower().endswith(".gif")

    @staticmethod
    def _gif_paint_url(url: str) -> str:
        """A CORS-friendly URL for freezing a GIF's first frame to a canvas. Discord's media proxy sends the
        headers a canvas needs; other hosts are used as-is (and fall back to a placeholder if they block it)."""
        return url.replace("cdn.discordapp.com", "media.discordapp.net") if "discordapp" in url else url

    def _tile_jump(self, jump: str) -> str:
        return (f"<a class='tilejump' href='{esc(jump)}' title='Jump to message' "
                f"onclick='event.stopPropagation()'>↪</a>") if jump else ""

    def _image_tile(self, url: str, open_url: str, cap: str, is_gif: bool, who: str = "", jump: str = "") -> str:
        data = (f"data-lb='{esc(url)}' data-lb-type='image' data-lb-open='{esc(open_url)}' "
                f"data-lb-cap='{esc(who)}'" + (f" data-lb-jump='{esc(jump)}'" if jump else ""))
        if is_gif:
            # Frozen: a canvas painted with the first frame (lazily, in-view only). The GIF only animates when
            # opened in the viewer — so a wall of GIFs never plays at once and the page stays smooth.
            return (f"<div class='tile gif' {data}><canvas class='giffreeze' "
                    f"data-gif='{esc(self._gif_paint_url(url))}'></canvas>"
                    f"<span class='gifbadge'>GIF</span>{self._tile_jump(jump)}{cap}</div>")
        return (f"<div class='tile' {data}><img src='{esc(url)}' loading='lazy' alt=''>"
                f"{self._tile_jump(jump)}{cap}</div>")

    def _media_tiles(self, m) -> list[str]:
        """Tile HTML for every piece of media in one message (attachments + embed images)."""
        ts = int(m.created_at.timestamp())
        who = esc(m.author.display_name)
        av = esc(getattr(getattr(m.author, "display_avatar", None), "url", ""))
        cap = (f"<span class='cap'><img class='capav' src='{av}' alt=''>{who} · "
               f"<time data-ts='{ts}'></time></span>")
        gid = getattr(getattr(m, "guild", None), "id", 0)
        cid = getattr(getattr(m, "channel", None), "id", 0)
        jump = f"/g/{gid}/c/{cid}?to={m.id}" if gid and cid else ""
        tiles = []
        for a in m.attachments:
            ct = a.content_type or ""
            if ct.startswith("image"):
                tiles.append(self._image_tile(a.url, a.url, cap, self._is_gif(a.url, ct), who, jump))
            elif ct.startswith("video"):
                jattr = f" data-lb-jump='{esc(jump)}'" if jump else ""
                tiles.append(f"<div class='tile' data-lb='{esc(a.url)}' data-lb-type='video' "
                             f"data-lb-cap='{esc(who)}'{jattr}>"
                             f"<video src='{esc(a.url)}#t=0.1' preload='metadata' muted></video>"
                             f"<span class='play'>▶</span>{self._tile_jump(jump)}{cap}</div>")
            else:
                kb = f"{a.size // 1024} KB" if getattr(a, "size", 0) else ""
                tiles.append(f"<a class='tile file' href='{esc(a.url)}' target='_blank' rel='noreferrer'>"
                             f"📎 {esc(a.filename)}<br><span class='muted'>{kb} · {who}</span>"
                             f"{self._tile_jump(jump)}</a>")
        for e in m.embeds:
            url = getattr(getattr(e, "thumbnail", None), "url", None) or getattr(getattr(e, "image", None), "url", None)
            if url:
                gif = self._is_gif(url) or getattr(e, "type", "") == "gifv"
                tiles.append(self._image_tile(url, getattr(e, "url", None) or url, cap, gif, who, jump))
        return tiles

    async def _media_scan(self, channel, before: int | None = None) -> tuple[list[str], int | None, bool]:
        """Scan one window of history for media. Returns (tiles, oldest_message_id, exhausted)."""
        kwargs = {"limit": MEDIA_SCAN}
        if before is not None:
            kwargs["before"] = discord.Object(id=before)
        tiles: list[str] = []
        oldest: int | None = None
        count = 0
        async for m in channel.history(**kwargs):
            count += 1
            oldest = m.id
            tiles.extend(self._media_tiles(m))
        return tiles, oldest, count < MEDIA_SCAN

    async def _media_html(self, channel) -> str:
        if not channel.permissions_for(channel.guild.me).read_message_history:
            return "<div class='dc-empty'>SYKE can't read this channel, so it can't show its media.</div>"
        try:
            tiles, oldest, done = await self._media_scan(channel)
        except discord.HTTPException:
            return "<div class='dc-empty'>Couldn't load media just now.</div>"
        empty = ("<div class='dc-empty' id='media-empty'>No media found yet — scanning older messages…</div>"
                 if not tiles and not done
                 else ("<div class='dc-empty'>No media in this channel.</div>" if not tiles else ""))
        attrs = (f"data-oldest='{oldest if oldest else ''}' data-done='{'1' if done else '0'}' "
                 "data-loading='0'")
        return f"<div class='media-grid' id='mediagrid' {attrs}>{''.join(tiles)}</div>{empty}"

    async def channel_media_page(self, request: web.Request) -> web.Response:
        """Next window of media for infinite scroll: JSON {tiles, oldest, done}."""
        user = self._user(request)
        if user is None:
            raise web.HTTPForbidden(text="login required")
        guild = self._guild_or_404(request)
        channel = self._channel_or_404(request, guild)
        before_raw = request.query.get("before")
        before = int(before_raw) if before_raw and before_raw.isdigit() else None
        try:
            tiles, oldest, done = await self._media_scan(channel, before)
        except discord.HTTPException:
            return web.json_response({"tiles": "", "oldest": None, "done": True})
        return web.json_response({"tiles": "".join(tiles), "oldest": oldest, "done": done})

    async def channel_messages(self, request: web.Request) -> web.Response:
        """Message list HTML. ?before=<message_id> pages older history; otherwise the latest."""
        user = self._user(request)
        if user is None:
            raise web.HTTPForbidden(text="login required")
        guild = self._guild_or_404(request)
        channel = self._channel_or_404(request, guild)
        before_raw = request.query.get("before")
        before = int(before_raw) if before_raw and before_raw.isdigit() else None
        after_raw = request.query.get("after")
        after = int(after_raw) if after_raw and after_raw.isdigit() else None
        return web.Response(text=await self._messages_html(channel, before, after=after), content_type="text/html")

    async def message_reactions(self, request: web.Request) -> web.Response:
        """Who reacted to one message, grouped by emoji."""
        user = self._user(request)
        if user is None:
            raise web.HTTPForbidden(text="login required")
        guild = self._guild_or_404(request)
        channel = self._channel_or_404(request, guild)
        try:
            mid = int(request.match_info["mid"])
        except ValueError:
            raise web.HTTPNotFound(text="bad message id")
        try:
            message = await channel.fetch_message(mid)
        except discord.HTTPException:
            return web.Response(text="<div class='rxp-empty'>Message not found.</div>", content_type="text/html")
        return web.Response(text=await self._reactions_html(guild, message), content_type="text/html")

    def _embed_html(self, e, guild, names) -> str:
        """Render one embed the way Discord does: author, title, description, fields, media, footer."""
        parts = []
        # Author line (name + icon), e.g. the target user on a `,av` card.
        au = getattr(e, "author", None)
        if au is not None and getattr(au, "name", None):
            icon = getattr(au, "icon_url", None)
            ic = f"<img class='ea-ic' src='{esc(icon)}' alt=''>" if icon else ""
            aname = esc(au.name)
            aurl = getattr(au, "url", None)
            if aurl:
                aname = f"<a href='{esc(aurl)}' target='_blank' rel='noreferrer'>{aname}</a>"
            parts.append(f"<div class='ea'>{ic}<span>{aname}</span></div>")
        link = getattr(e, "url", None)
        title = render_emoji(e.title, guild) if e.title else ""
        if title:
            parts.append(f"<a class='et' href='{esc(link)}' target='_blank' rel='noreferrer'>{title}</a>"
                         if link else f"<div class='et'>{title}</div>")
        if e.description:
            parts.append(f"<div class='ed'>{render_content(e.description[:1800], guild, names)}</div>")
        fields = getattr(e, "fields", []) or []
        if fields:
            fs = []
            for f in fields:
                inline = " inline" if getattr(f, "inline", False) else ""
                fs.append(f"<div class='ef{inline}'><div class='efn'>{esc(f.name)}</div>"
                          f"<div class='efv'>{render_content((f.value or '')[:800], guild, names)}</div></div>")
            parts.append(f"<div class='efs'>{''.join(fs)}</div>")
        video_url = getattr(getattr(e, "video", None), "url", None)
        image_url = getattr(getattr(e, "image", None), "url", None)
        thumb_url = getattr(getattr(e, "thumbnail", None), "url", None)
        if getattr(e, "type", "") == "gifv" and video_url:
            parts.append(f"<video class='emb-img' src='{esc(video_url)}' autoplay loop muted "
                         f"playsinline preload='metadata'></video>")
        elif image_url:
            parts.append(f"<img class='emb-img' src='{esc(image_url)}' loading='lazy' alt=''>")
        foot = getattr(e, "footer", None)
        ftext = getattr(foot, "text", None) if foot is not None else None
        ets = getattr(e, "timestamp", None)
        if ftext or ets:
            ficon = getattr(foot, "icon_url", None) if foot is not None else None
            fi = f"<img class='ef-ic' src='{esc(ficon)}' alt=''>" if ficon else ""
            stamp = f" · <time data-ts='{int(ets.timestamp())}'></time>" if ets else ""
            parts.append(f"<div class='eft'>{fi}<span>{esc(ftext or '')}{stamp}</span></div>")
        # Thumbnail sits top-right; only when it isn't already the main image.
        thumb = (f"<img class='eth' src='{esc(thumb_url)}' loading='lazy' alt=''>"
                 if thumb_url and thumb_url != image_url else "")
        if not parts and not thumb:
            return ""
        accent = getattr(getattr(e, "colour", None), "value", None)
        bar = f" style='border-left-color:#{accent:06x}'" if accent else ""
        # Always wrap the text column in .emb-main, so inside the flex row it stays one column next to the
        # thumbnail instead of each part collapsing into its own sliver (which wrapped text one char per line).
        return f"<div class='emb'{bar}><div class='emb-main'>{''.join(parts)}</div>{thumb}</div>"

    def _components_html(self, components, guild, names) -> str:
        """Render a Components-V2 message (what many modern bots like .fmbot now send)."""
        return "".join(self._component_html(c, guild, names) for c in (components or []))

    def _component_html(self, c, guild, names) -> str:
        kind = _ctype(c)

        def media_url(media):
            return getattr(media, "url", None) or getattr(media, "proxy_url", None)

        if kind == "text_display":
            txt = getattr(c, "content", "") or ""
            return f"<div class='cv-text'>{render_content(txt[:2000], guild, names)}</div>" if txt.strip() else ""
        if kind == "thumbnail":
            u = media_url(getattr(c, "media", None))
            return (f"<a class='att cv-thumb' href='{esc(u)}' target='_blank' rel='noreferrer'>"
                    f"<img src='{esc(u)}' loading='lazy' alt=''></a>") if u else ""
        if kind == "media_gallery":
            imgs = []
            for it in getattr(c, "items", []) or []:
                u = media_url(getattr(it, "media", None))
                if u:
                    imgs.append(f"<a class='att' href='{esc(u)}' target='_blank' rel='noreferrer'>"
                                f"<img src='{esc(u)}' loading='lazy' alt=''></a>")
            return f"<div class='cv-gallery'>{''.join(imgs)}</div>" if imgs else ""
        if kind == "section":
            kids = "".join(self._component_html(k, guild, names) for k in getattr(c, "children", []) or [])
            acc = getattr(c, "accessory", None)
            acch = self._component_html(acc, guild, names) if acc is not None else ""
            return f"<div class='cv-section'><div class='cv-main'>{kids}</div>{acch}</div>"
        if kind == "container":
            kids = "".join(self._component_html(k, guild, names) for k in getattr(c, "children", []) or [])
            col = getattr(c, "accent_colour", None) or getattr(c, "accent_color", None)
            val = getattr(col, "value", None)
            bar = f" style='border-left-color:#{val:06x}'" if val else ""
            return f"<div class='cv-box'{bar}>{kids}</div>" if kids else ""
        if kind == "file":
            u = media_url(getattr(c, "media", None))
            name = getattr(c, "name", None) or "file"
            return (f"<a class='att att-file' href='{esc(u)}' target='_blank' rel='noreferrer'>"
                    f"<span class='fi'>📎</span><span class='fn'>{esc(name)}</span></a>") if u else ""
        if kind == "separator":
            return "<hr class='cv-sep'>"
        if kind == "action_row":
            return "".join(self._component_html(k, guild, names) for k in getattr(c, "children", []) or [])
        if kind == "button":
            label = getattr(c, "label", None) or ""
            url = getattr(c, "url", None)
            if not label and not url:
                return ""
            inner = esc(label or "link")
            return (f"<a class='cv-btn' href='{esc(url)}' target='_blank' rel='noreferrer'>{inner}</a>"
                    if url else f"<span class='cv-btn'>{inner}</span>")
        return ""

    async def _reactions_html(self, guild: discord.Guild, message: discord.Message) -> str:
        groups = []
        for reaction in getattr(message, "reactions", []) or []:
            e = reaction.emoji
            if getattr(e, "id", None):
                glyph = f"<img class='ie' src='{esc(getattr(e, 'url', ''))}' alt='{esc(getattr(e, 'name', ''))}'>"
            else:
                glyph = esc(str(e))
            chips = []
            try:
                async for u in reaction.users(limit=60):
                    name = getattr(u, "display_name", None) or getattr(u, "name", None) or f"User {u.id}"
                    av = getattr(getattr(u, "display_avatar", None), "url", "")
                    chips.append(
                        f"<a class='rxp-u' href='/g/{guild.id}/u/{u.id}'>"
                        f"<img src='{esc(av)}' alt='' loading='lazy'>{esc(name)}</a>")
            except discord.HTTPException:
                pass
            extra = f"<span class='muted'>+{reaction.count - len(chips)} more</span>" if reaction.count > len(chips) else ""
            groups.append(
                f"<div class='rxp-group'><div class='rxp-emoji'>{glyph}<span>{reaction.count}</span></div>"
                f"<div class='rxp-users'>{''.join(chips) or '<span class=muted>no one</span>'}{extra}</div></div>")
        if not groups:
            return "<div class='rxp-empty'>No reactions on this message.</div>"
        return "".join(groups)

    # Live updates (WebSocket)

    async def channel_ws(self, request: web.Request) -> web.WebSocketResponse:
        if self._user(request) is None:
            raise web.HTTPUnauthorized(text="login required")
        guild = self._guild_or_404(request)
        channel = self._channel_or_404(request, guild)
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        self._subs[channel.id].add(ws)
        try:
            async for _ in ws:  # Keep the socket open; we only push, never read.
                pass
        finally:
            self._subs[channel.id].discard(ws)
        return ws

    async def _broadcast(self, channel_id: int, payload: dict) -> None:
        subs = self._subs.get(channel_id)
        if not subs:
            return
        for ws in list(subs):
            try:
                await ws.send_json(payload)
            except Exception:
                subs.discard(ws)

    async def _live_refs(self, message: discord.Message) -> tuple[dict, set]:
        """Resolve a single live message's reply target for the WS render."""
        ref = getattr(message, "reference", None)
        if ref is None or getattr(getattr(ref, "type", None), "name", "default") == "forward":
            return {}, set()
        mid = getattr(ref, "message_id", None)
        if mid is None or self._is_message(getattr(ref, "resolved", None)):
            return {}, set()
        try:
            return {mid: await message.channel.fetch_message(mid)}, set()
        except discord.NotFound:
            return {}, {mid}
        except discord.HTTPException:
            return {}, set()

    # Live monitor (every message, edit, delete, reaction, join and voice change)

    async def live_ws(self, request: web.Request) -> web.WebSocketResponse:
        if self._user(request) is None:
            raise web.HTTPUnauthorized(text="login required")
        scope = self._guild_or_404(request).id if "gid" in request.match_info else 0
        ws = web.WebSocketResponse(heartbeat=30, compress=True)
        await ws.prepare(request)
        self.live.feeds[scope].add(ws)
        try:
            async for _ in ws:
                pass
        finally:
            self.live.feeds[scope].discard(ws)
        return ws

    def _backfill(self, guild_id: int | None, limit: int = 60) -> str:
        """The latest messages SYKE has seen in this scope, so the feed isn't empty on open."""
        items = []
        for mid in reversed(self.live.recent):
            seen = self.live.recent[mid]
            if guild_id and seen.guild_id != guild_id:
                continue
            guild = self.bot.get_guild(seen.guild_id)
            if guild is None:
                continue
            message = self.live.cached(mid)
            body = self._one_message(message, None, {}, set()) if message is not None else self.live._quote(seen)
            item = self.live.item("msg", guild, seen.channel_id, body, icon="💬", label="Message",
                                  message_id=mid, user_id=seen.author_id)["html"]
            items.append(item.replace(f"data-ts='{int(time.time())}'", f"data-ts='{int(seen.created)}'"))
            if len(items) >= limit:
                break
        return "".join(items)

    async def live_page(self, request: web.Request) -> web.Response:
        user = self._user(request)
        if user is None:
            raise web.HTTPFound("/login")
        guild = self._guild_or_404(request) if "gid" in request.match_info else None
        if guild is not None:
            title = f"Live · {guild.name}"
            options = "".join(f"<option value='{c.id}'>#{esc(c.name)}</option>"
                              for c in guild.text_channels)
            picker = f"<select id='fsel' data-attr='c'><option value=''>All channels</option>{options}</select>"
            back = f"<a href='/g/{guild.id}'>← {esc(guild.name)}</a> · <a href='/live'>All servers</a>"
        else:
            title = "Live · all servers"
            options = "".join(f"<option value='{g.id}'>{esc(g.name)}</option>"
                              for g in sorted(self.bot.guilds, key=lambda g: g.name.lower()))
            picker = f"<select id='fsel' data-attr='g'><option value=''>All servers</option>{options}</select>"
            back = "<a href='/'>← Servers</a>"
        kinds = [("msg", "💬 Messages"), ("edit", "✏️ Edits"), ("del", "🗑️ Deletes"), ("rx", "✨ Reactions"),
                 ("join", "📥 Joins"), ("leave", "📤 Leaves"), ("voice", "🎙️ Voice")]
        chips = "".join(f"<label class='chip'><input type='checkbox' value='{k}' checked> {esc(t)}</label>"
                        for k, t in kinds)
        body = (
            f"<div class='live{' scoped' if guild is not None else ''}'><div class='muted'>{back}</div>"
            f"<div class='live-top'><h1><span id='live-dot' class='dot-live'></span> {esc(title)}</h1>"
            "<span class='live-rate muted' id='rate'></span></div>"
            f"<div class='live-bar'>{picker}"
            "<input id='fq' type='search' placeholder='Filter by text or name…' autocomplete='off'>"
            "<button id='pause' class='btn sm' type='button'>Pause</button>"
            "<button id='clear' class='btn sm' type='button'>Clear</button></div>"
            f"<div class='live-kinds'>{chips}</div>"
            f"<div id='feed' class='feed'>{self._backfill(guild.id if guild else None)}</div>"
            "<div id='feed-empty' class='note'>Waiting for activity… new messages, edits, deletes, reactions, "
            "joins and voice changes appear here the moment they happen.</div></div>"
            "<script>" + LIVE_JS + "</script>"
        )
        return layout(title, body, user=user)

    # Actions

    async def say(self, request: web.Request) -> web.Response:
        guild, data, _ = await self._post_guild(request)
        cid = int(request.match_info["cid"])
        channel = guild.get_channel(cid)
        content = (data.get("content") or "").strip()
        back = f"/g/{guild.id}/c/{cid}"
        if channel is None or not hasattr(channel, "send") or not content:
            raise self._redirect(back, err="Nothing to send.")
        reply_to = (data.get("reply_to") or "").strip()
        reference = (discord.MessageReference(message_id=int(reply_to), channel_id=cid, guild_id=guild.id,
                                              fail_if_not_exists=False) if reply_to.isdigit() else None)
        allowed = discord.AllowedMentions(everyone=False, roles=False, replied_user=bool(data.get("ping")))
        try:
            await channel.send(content[:2000], reference=reference, allowed_mentions=allowed)
        except discord.HTTPException:
            raise self._redirect(back, err="Discord refused to send that.")
        log.info("Owner sent a message as SYKE in %s/#%s", guild.id, getattr(channel, "name", cid))
        raise self._redirect(back, ok="Sent.")

    async def moderate(self, request: web.Request) -> web.Response:
        guild, data, user = await self._post_guild(request)
        back = f"/g/{guild.id}"
        try:
            target_id = int((data.get("user_id") or "").strip())
        except ValueError:
            raise self._redirect(back, err="That member ID isn't a number.")
        action = (data.get("action") or "").strip()
        reason = (data.get("reason") or "").strip()[:400] or "via owner dashboard"
        duration = (data.get("duration") or "").strip()
        seconds = parse_duration(duration) if duration else None
        kinds = [k for k in (await request.post()).getall("kind", []) if k in KINDS]
        try:
            message = await self._do_moderation(guild, target_id, action, reason, seconds, kinds, user)
        except discord.Forbidden:
            raise self._redirect(back, err="Discord refused. Check SYKE's role and permissions.")
        except discord.HTTPException as exc:
            raise self._redirect(back, err=f"Discord error: {exc.text[:80] if hasattr(exc, 'text') else exc}")
        except ValueError as exc:
            raise self._redirect(back, err=str(exc))
        raise self._redirect(back, ok=message)

    async def _do_moderation(self, guild, target_id, action, reason, seconds, kinds, user) -> str:
        storage = self.bot.storage
        mod = self.bot.get_cog("Moderation")
        member = guild.get_member(target_id)
        if member is None and action not in ("ban", "unban"):
            try:
                member = await guild.fetch_member(target_id)
            except discord.NotFound:
                raise ValueError("That member isn't in the server.")

        if action == "timeout":
            if not seconds:
                raise ValueError("Give a duration like 10m for a timeout.")
            await member.timeout(timedelta(seconds=min(seconds, 28 * 86400)), reason=reason)
            storage.add_case(guild.id, target_id, user[0], "timeout", reason, seconds)
            return f"Timed out {member.display_name} for {human_duration(seconds)}."
        if action == "untimeout":
            await member.timeout(None, reason=reason)
            storage.add_case(guild.id, target_id, user[0], "untimeout", reason)
            return f"Timeout ended for {member.display_name}."
        if action == "kick":
            await member.kick(reason=reason)
            storage.add_case(guild.id, target_id, user[0], "kick", reason)
            return f"Kicked {member.display_name}."
        if action == "ban":
            await guild.ban(discord.Object(id=target_id), reason=reason, delete_message_seconds=0)
            storage.add_case(guild.id, target_id, user[0], "ban", reason)
            return f"Banned {target_id}."
        if action == "unban":
            await guild.unban(discord.Object(id=target_id), reason=reason)
            storage.add_case(guild.id, target_id, user[0], "unban", reason)
            return f"Unbanned {target_id}."
        if action in ("restrict", "unrestrict"):
            if mod is None:
                raise ValueError("Moderation isn't loaded.")
            chosen = tuple(kinds) if kinds else ("images", "links")
            if action == "restrict":
                roles = []
                for kind in chosen:
                    role, created = await mod.ensure_role(guild, kind)
                    roles.append(role)
                    if created:
                        mod.queue_overwrites(guild, role, kind)
                await member.add_roles(*roles, reason=reason)
                expires = time.time() + seconds if seconds else None
                for kind in chosen:
                    storage.restrict(guild.id, target_id, kind, expires_at=expires, reason=reason,
                                     moderator_id=user[0])
                mod.forget_cache(guild.id)
                storage.add_case(guild.id, target_id, user[0], f"restrict ({', '.join(chosen)})", reason, seconds)
                return f"Restricted {member.display_name} from {', '.join(chosen)}."
            lifted = storage.unrestrict(guild.id, target_id, list(kinds) if kinds else None)
            roles = [r for r in await mod.roles_for(guild, lifted or KINDS) if r in getattr(member, 'roles', [])]
            if roles:
                await member.remove_roles(*roles, reason=reason)
            mod.forget_cache(guild.id)
            storage.add_case(guild.id, target_id, user[0], f"unrestrict ({', '.join(lifted) or 'all'})", reason)
            return f"Lifted restrictions on {member.display_name}."
        raise ValueError("Unknown action.")

    async def change_setting(self, request: web.Request) -> web.Response:
        guild, data, _ = await self._post_guild(request)
        back = f"/g/{guild.id}"
        field = (data.get("field") or "").strip()
        storage = self.bot.storage
        if field == "track":
            storage.track(guild.id, int(data["value"]))
            self.bot.scanner.invalidate(guild.id)
            raise self._redirect(back, ok="Channel tracked.")
        if field == "untrack":
            storage.untrack(guild.id, int(data["value"]))
            self.bot.scanner.invalidate(guild.id)
            raise self._redirect(back, ok="Channel untracked.")
        if field == "bulk":
            prefix = (data.get("prefix") or "").strip()
            if prefix and len(prefix) <= 5 and not any(c.isspace() for c in prefix):
                self.bot.set_prefix(guild.id, None if prefix == self.settings.default_prefix else prefix)
            tz = (data.get("timezone") or "").strip()
            from zoneinfo import available_timezones
            if tz and tz in available_timezones():
                storage.set_timezone(guild.id, tz)
            raise self._redirect(back, ok="Settings saved.")
        raise self._redirect(back, err="Unknown setting.")

    async def leave(self, request: web.Request) -> web.Response:
        guild, _, _ = await self._post_guild(request)
        name = guild.name
        try:
            await guild.leave()
        except discord.HTTPException:
            raise self._redirect(f"/g/{guild.id}", err="Couldn't leave right now.")
        log.info("Owner made SYKE leave %s (%s)", name, guild.id)
        raise self._redirect("/", ok=f"Left {name}.")

    async def rescan(self, request: web.Request) -> web.Response:
        guild, _, _ = await self._post_guild(request)
        self.bot.scanner.invalidate(guild.id)
        self.bot.spawn(self.bot.analyze(guild))
        raise self._redirect(f"/g/{guild.id}", ok="Rescanning.")

    async def clear_data(self, request: web.Request) -> web.Response:
        guild, _, _ = await self._post_guild(request)
        removed = self.bot.storage.forget(guild.id)
        self.bot.bump_history(guild.id)
        raise self._redirect(f"/g/{guild.id}", ok=f"Deleted {removed} stored messages.")
