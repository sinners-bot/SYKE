import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Check, Download, EllipsisVertical, MonitorDown, Share, SquarePlus, X } from "lucide-react";

/* Add SYKE to the Home Screen. iPhone and iPad have no install button a site can press, so we show the three taps;
   Android and desktop Chrome get a real Install button when the browser offers one. */

type Platform = "ios" | "android" | "desktop";

interface InstallEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

let deferred: InstallEvent | null = null;
if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferred = e as InstallEvent;
  });
}

export function platform(): Platform {
  const ua = navigator.userAgent;
  const ipad = navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1;
  if (/iphone|ipad|ipod/i.test(ua) || ipad) return "ios";
  if (/android/i.test(ua)) return "android";
  return "desktop";
}

export function installed(): boolean {
  return window.matchMedia?.("(display-mode: standalone)").matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true;
}

const IOS_STEPS = [
  { icon: Share, title: "Tap Share", text: "In Safari it's the square with an arrow, at the bottom of the screen (on iPad, at the top). In Chrome, it's in the address bar." },
  { icon: SquarePlus, title: "Tap “Add to Home Screen”", text: "Scroll down the list if you don't see it. If there's an “Open as Web App” switch, leave it on." },
  { icon: Check, title: "Tap Add", text: "SYKE lands on your Home Screen and opens full screen, like an app." },
];
const ANDROID_STEPS = [
  { icon: EllipsisVertical, title: "Open the browser menu", text: "The three dots at the top right in Chrome." },
  { icon: Download, title: "Tap “Install app”", text: "Some phones call it “Add to Home screen”." },
  { icon: Check, title: "Tap Install", text: "SYKE gets its own icon and opens without the browser bars." },
];
const DESKTOP_STEPS = [
  { icon: MonitorDown, title: "Look at the address bar", text: "Chrome and Edge show an install icon at its right end." },
  { icon: Download, title: "Click Install", text: "Or open the browser menu and choose “Install SYKE”." },
  { icon: Check, title: "Open it from your apps", text: "It gets its own window, Dock or taskbar icon." },
];

export default function InstallPage() {
  const [os, setOs] = useState<Platform>(platform());
  const [can, setCan] = useState(Boolean(deferred));
  const [done, setDone] = useState(installed());

  useEffect(() => {
    const ready = (e: Event) => {
      e.preventDefault();
      deferred = e as InstallEvent;
      setCan(true);
    };
    const gotIt = () => setDone(true);
    window.addEventListener("beforeinstallprompt", ready);
    window.addEventListener("appinstalled", gotIt);
    return () => {
      window.removeEventListener("beforeinstallprompt", ready);
      window.removeEventListener("appinstalled", gotIt);
    };
  }, []);

  async function install() {
    if (!deferred) return;
    await deferred.prompt();
    const choice = await deferred.userChoice;
    if (choice.outcome === "accepted") setDone(true);
    deferred = null;
    setCan(false);
  }

  const steps = os === "ios" ? IOS_STEPS : os === "android" ? ANDROID_STEPS : DESKTOP_STEPS;

  return (
    <section className="page narrow install">
      <p className="eyebrow-plain">SYKE on your phone</p>
      <h1 className="page-title">Add SYKE to your Home Screen</h1>
      <p className="page-lede">
        It opens full screen, straight to your servers, and stays logged in. No App Store, nothing to update.
      </p>
      {done ? (
        <p className="toast ok static"><Check size={16} aria-hidden="true" /> SYKE is installed on this device.</p>
      ) : can ? (
        <button className="btn" type="button" onClick={install}>
          <Download size={17} aria-hidden="true" /> Install SYKE
        </button>
      ) : null}

      <div className="segmented os-pick" role="radiogroup" aria-label="Your device">
        {(["ios", "android", "desktop"] as Platform[]).map((p) => (
          <button key={p} type="button" role="radio" aria-checked={os === p} className={os === p ? "on" : undefined}
            onClick={() => setOs(p)}>
            {p === "ios" ? "iPhone and iPad" : p === "android" ? "Android" : "Computer"}
          </button>
        ))}
      </div>

      <div className="install-flow">
        <Phone os={os} />
        <ol className="steps">
          {steps.map((s, i) => (
            <li key={s.title}>
              <span className="step-n" aria-hidden="true">{i + 1}</span>
              <span className="step-icon"><s.icon size={20} aria-hidden="true" /></span>
              <span>
                <strong>{s.title}</strong>
                <span className="muted">{s.text}</span>
              </span>
            </li>
          ))}
        </ol>
      </div>
      <p className="muted small">
        On iPhone, this works from Safari, or from Chrome on iOS 16.4 and newer.{" "}
        <Link to="/servers">Back to your servers</Link>
      </p>
    </section>
  );
}

/** A small drawn phone showing where the buttons are, so the steps have something to point at. */
function Phone({ os }: { os: Platform }) {
  if (os === "desktop") {
    return (
      <div className="mock laptop" aria-hidden="true">
        <div className="mock-bar">
          <span className="mock-url">sykebot.vercel.app</span>
          <span className="mock-hot"><MonitorDown size={14} /></span>
        </div>
        <div className="mock-screen"><span className="mock-logo">S</span></div>
      </div>
    );
  }
  return (
    <div className="mock phone" aria-hidden="true">
      <div className="mock-notch" />
      {os === "android" && <div className="mock-top"><span className="mock-url">sykebot.vercel.app</span>
        <span className="mock-hot"><EllipsisVertical size={14} /></span></div>}
      <div className="mock-screen"><span className="mock-logo">S</span></div>
      {os === "ios" && (
        <div className="mock-bottom">
          <span className="mock-url">sykebot.vercel.app</span>
          <span className="mock-hot"><Share size={14} /></span>
        </div>
      )}
      <div className="mock-sheet">
        <span className="mock-row"><SquarePlus size={13} /> Add to Home Screen</span>
      </div>
    </div>
  );
}

/** A one-time nudge for iPhone and Android visitors who haven't added SYKE yet. */
export function InstallBanner() {
  const [show, setShow] = useState(false);
  useEffect(() => {
    let seen = false;
    try {
      seen = localStorage.getItem("syke-install-dismissed") === "1";
    } catch {
      seen = false;
    }
    setShow(!seen && !installed() && platform() !== "desktop");
  }, []);
  if (!show) return null;
  const dismiss = () => {
    setShow(false);
    try {
      localStorage.setItem("syke-install-dismissed", "1");
    } catch {
      /* private mode: it just shows again next time */
    }
  };
  return (
    <div className="install-banner" role="region" aria-label="Get the app">
      <img src="/apple-touch-icon.png" alt="" width={36} height={36} />
      <span>
        <strong>Put SYKE on your Home Screen</strong>
        <span className="muted small">Opens like an app. Takes three taps.</span>
      </span>
      <Link className="btn small" to="/install" onClick={dismiss}>Show me</Link>
      <button className="icon-btn" type="button" aria-label="Not now" onClick={dismiss}>
        <X size={18} aria-hidden="true" />
      </button>
    </div>
  );
}
