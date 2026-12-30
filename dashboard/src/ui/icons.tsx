import type { LucideIcon } from "lucide-react";
import {
  Activity, AtSign, BookOpen, Braces, Dices, Gift, Heart, HeartPulse, LayoutDashboard, MessageCircle,
  MessageSquareReply, Music, Palette, ScanFace, Settings, ShieldCheck, Spade, Tags, Ticket, ToggleRight, TrendingUp,
  Users, Wallet, Smartphone, DoorOpen, Hand, Shield, Cake, Rocket, Star, Volume2, Bell, FileText, Megaphone, Layers,
  Lock, Hash, Sparkles, Image, Smile, Briefcase, Crown, Coins,
} from "lucide-react";

/** Icons by name: the bot sends names (no emoji as art), the dashboard draws them. */
const ICONS: Record<string, LucideIcon> = {
  "message-circle": MessageCircle,
  "at-sign": AtSign,
  "heart-pulse": HeartPulse,
  "scan-face": ScanFace,
  dice: Dices,
  users: Users,
  heart: Heart,
  "book-open": BookOpen,
  music: Music,
  wallet: Wallet,
  coins: Coins,
  economy: Coins,
  briefcase: Briefcase,
  owner: Crown,
  spade: Spade,
  "trending-up": TrendingUp,
  gift: Gift,
  overview: LayoutDashboard,
  features: ToggleRight,
  tickets: Ticket,
  colours: Palette,
  rolemenus: Tags,
  embeds: Braces,
  autoreplies: MessageSquareReply,
  settings: Settings,
  safety: ShieldCheck,
  install: Smartphone,
  activity: Activity,
  // settings sections
  general: Settings,
  welcome: Hand,
  verify: ShieldCheck,
  joinleave: DoorOpen,
  birthdays: Cake,
  boosts: Rocket,
  starboard: Star,
  channels: Image,
  voicemaster: Volume2,
  bump: Bell,
  autorole: Users,
  confessions: Lock,
  games: Hash,
  logs: FileText,
  automod: Shield,
  protection: ShieldCheck,
  levels: TrendingUp,
  announce: Megaphone,
  layers: Layers,
  sparkles: Sparkles,
  smile: Smile,
};

export function Glyph({ name, size = 18, className }: { name: string; size?: number; className?: string }) {
  const Shape = ICONS[name] ?? Sparkles;
  return <Shape size={size} strokeWidth={2} className={className} aria-hidden="true" focusable={false} />;
}
