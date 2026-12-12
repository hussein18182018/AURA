import React, { useState, useEffect, useRef, useCallback, useMemo, forwardRef, useImperativeHandle } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { Mic } from "lucide-react";
import { ArrowUp } from "lucide-react";
import bootSound from "./assets/Loading screen sound.mp3";

/* ============================================================
   AURA — Adaptive Unified Reasoning Agent
   Private AI operating system. Chat-first workspace, not a HUD.

   Connects to:
     WS   ws://localhost:8000/ws        live agent_step + claude.* events
     POST http://localhost:8000/chat    streamed token generation (SSE)
      GET  http://localhost:8000/system/metrics
      GET  http://localhost:8000/memory/stats
      GET  http://localhost:8000/memory/list
      GET  http://localhost:8000/memory/debug (diagnostics only)
      POST http://localhost:8000/session/debug-flags

   AURA Core is a persistent CSS-3D orbital scene — one octahedron core plus
   orbiting capability modules (Memory, Models, Voice, Vision, Agents,
   Automation, System) that share the same 3D group, so dragging the core
   tilts the whole system together. It's always mounted, always draggable,
   always clickable — no popup/focus mode. See the note above
   AuraCore3D for why this is raw Three.js rather than React Three Fiber.

   Memory / Health run on local session state until dedicated backend
   endpoints exist for them — no fake timers, no invented "live" numbers
   beyond what the panels declare.
   ============================================================ */

// Easy tuning: AURA Core/orbs auto-hide delay (ms) — single knob for the auto-hide timing
const CORE_AUTO_HIDE_DELAY_MS = 4000;

const API_BASE = "http://localhost:8000";
const WS_URL = "ws://localhost:8000/ws";
const SESSION_ID = "aura_" + Math.random().toString(36).slice(2, 10);
const LEFT_PANEL_WIDTH = 340;

const COLORS = {
  bg: "#080616fb",
  bgDeep: "#212122",
  panel: "#454645",
  panelRaised: "#1F6E8C",
  toastBackground: "#282827",
  panelGlass: "#092328",
  border: "rgba(0, 0, 0, 0.15)",
  borderSoft: "rgba(0,255,150,0.08)",
  borderGlass: "rgba(140,180,255,0.14)",
  neon: "#0ddc8d",
  neonDim: "#00FF9C55",
  neonFaint: "#00FF9C14",
  secondary: "#00E5FF",
  secondaryDim: "#00E5FF55",
  blue: "#4EA1FF",
  blueDim: "#4EA1FF55",
  purple: "#B98CFF",
  purpleDim: "#B98CFF55",
  warning: "#FFB000",
  danger: "#FF6B6B",
  text: "#E8ECEA",
  textDim: "#a6a8a7",
  textFaint: "#eef0ff",
};

/* AURA's state -> color language. Idle reads calm/blue, listening reads
   alert/green, thinking reads active/amber, speaking reads warm/purple —
   the core's glow and the orbit rings always speak the same color the
   state label says, nothing arbitrary. */
const STATE_COLOR = {
  idle: COLORS.blue,
  listening: COLORS.neon,
  thinking: COLORS.warning,
  searching_memory: COLORS.secondary,
  executing: COLORS.warning,
  answering: COLORS.purple,
};
function stateColor(state) { return STATE_COLOR[state] || COLORS.blue; }

const SANS = "Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif";
const MONO = "ui-monospace, 'SFMono-Regular', Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace";

const SUGGESTIONS = [
  { icon: "📊", label: "Analyze my system" },
  { icon: "🧠", label: "Show latest memory" },
  { icon: "🤖", label: "Show system status" },
  { icon: "✓", label: "Run health check" },
  { icon: "⚙", label: "Manage agents" },
  { icon: "🔎", label: "Search knowledge" },
];

const SLASH_COMMANDS = [
  { cmd: "memory", desc: "Show latest memory report" },
  { cmd: "health", desc: "Run a full health check" },
  { cmd: "agents", desc: "List active agents" },
  { cmd: "models", desc: "Show loaded models" },
  { cmd: "system", desc: "Show system resource usage" },
];

/* ---------- utilities ---------- */

function clamp(v, min, max) { return Math.min(max, Math.max(min, v)); }

function escapeRegExp(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/* Patterns that indicate the user wants an uploaded attachment stored in
   long-term memory rather than just referenced in the chat. */
const MEMORY_INTENT_RE = /(?:add|put)\s+(?:this|it|.+?)\s+(?:file\s+)?(?:to|into)\s+(?:my\s+|your\s+|the\s+|our\s+)?memory|remember\s+(?:this|it)|save\s+(?:this|it)|store\s+(?:this|it)|(?:index|ingest)\s+(?:this|it(?:\s+file)?)/i;

function useNow() {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  return now;
}

function uid() { return Math.random().toString(36).slice(2, 10); }

// Speaks `text` through the PC's audio output. Cancels any utterance
// already in flight so responses never overlap/stack. `onEnd` always
// fires — on success, error, or if speech synthesis isn't available —
// so callers can chain non-blocking follow-up state without special-casing
// the no-speech-support case.
//
// Text passes through sanitizeForSpeech() first: the chat bubble keeps the
// original markdown/emoji response, but the TTS engine must never read
// asterisks or emoji names aloud.
function sanitizeForSpeech(text) {
  if (!text) return text;
  try {
    let out = String(text);
    out = out.replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1");           // links/images -> label
    out = out.replace(/^[ \t]*(`{3,}|~{3,}).*$/gm, "");            // code fences
    out = out.replace(/^[ \t]*(?:#{1,6}|>[ \t]*|[-*+][ \t]+|(?:-{3,}|\*{3,}|_{3,}))[ \t]*/gm, "");
    let prev = null;
    while (prev !== out) {                                          // **bold** / *em* -> inner text
      prev = out;
      out = out.replace(/(\*{1,3}|_{1,3})(?=\S)(.+?)(?<=\S)\1/g, "$2");
    }
    out = out.replace(/\p{Extended_Pictographic}|\p{Emoji_Modifier}/gu, " "); // emoji
    out = out.replace(/[\u2190-\u2BFF\u3030-\u303F\u3297\u3299\uFE0E\uFE0F]/g, ""); // arrows/symbols/variation selectors
    out = out.replace(/[\u200B-\u200F\u202A-\u202E\u2060-\u2064\uFEFF]/g, "");
    out = out.replace(/[*_`~]+/g, "");
    out = out.replace(/[ \t]+/g, " ");
    out = out.replace(/\s*\n\s*/g, "\n");
    return out.trim();
  } catch {
    return text;
  }
}

function speakOnPC(rawText, { onEnd } = {}) {
  const text = sanitizeForSpeech(rawText);
  if (typeof window === "undefined" || !window.speechSynthesis || !text) {
    onEnd?.();
    return;
  }
  try {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.onend = () => onEnd?.();
    utter.onerror = () => onEnd?.();
    window.speechSynthesis.speak(utter);
  } catch {
    onEnd?.();
  }
}

const AUDIO_PREF_KEY = "aura_hud_audio_enabled";

function loadAudioPref() {
  try {
    const v = window.localStorage.getItem(AUDIO_PREF_KEY);
    return v === null ? true : v === "1";
  } catch {
    return true;
  }
}

function saveAudioPref(enabled) {
  try { window.localStorage.setItem(AUDIO_PREF_KEY, enabled ? "1" : "0"); } catch { /* best effort */ }
}

function timeAgo(ts) {
  if (!ts) return "—";
  const s = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.floor(h / 24);
  return d === 1 ? "yesterday" : `${d}d ago`;
}

function formatLastSync(iso) {
  if (!iso) return "Never";
  const t = new Date(iso).getTime();
  if (isNaN(t)) return "Never";
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.floor(h / 24);
  return d === 1 ? "yesterday" : `${d}d ago`;
}

/* ============================================================
   Toast notification system (self-contained — no external
   @/components/ui import required; swap in shadcn's Toaster
   if your project already has one installed)
   ============================================================ */

const ToastContext = React.createContext(null);

function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);

  const dismiss = useCallback((id) => {
    setToasts((t) => t.filter((x) => x.id !== id));
  }, []);

  const toast = useCallback(({ title, description, variant = "default", duration = 4200, centered = false }) => {
    const id = uid();
    setToasts((t) => [...t.slice(-3), { id, title, description, variant, centered }]);
    if (duration) setTimeout(() => dismiss(id), duration);
    return id;
  }, [dismiss]);

  return (
    <ToastContext.Provider value={toast}>
      {children}
      <div style={{
        position: "fixed", top: 16, right: 16, zIndex: 1000,
        display: "flex", flexDirection: "column", gap: 8, width: 300, pointerEvents: "none",
      }}>
        {toasts.map((t) => (
          <div key={t.id} className="aura-toast-in" style={{
            pointerEvents: "auto",
            background: COLORS.toastBackground,
            border: `1px solid ${t.variant === "error" ? COLORS.danger : t.variant === "success" ? COLORS.neonDim : COLORS.border}`,
            borderLeft: `3px solid ${t.variant === "error" ? COLORS.danger : t.variant === "success" ? COLORS.neon : COLORS.secondary}`,
            borderRadius: 8, padding: "10px 12px", boxShadow: "0 10px 30px #00000099",
            cursor: "pointer",
            textAlign: t.centered ? "center" : "left",
          }} onClick={() => dismiss(t.id)}>
            <div style={{ fontFamily: SANS, fontSize: 12.5, fontWeight: 700, color: COLORS.text, textAlign: t.centered ? "center" : "left" }}>{t.title}</div>
            {t.description && (
              <div style={{ fontFamily: SANS, fontSize: 11.5, color: COLORS.textDim, marginTop: t.centered ? 4 : 2, textAlign: t.centered ? "center" : "left", whiteSpace: "pre-line", lineHeight: 1.4 }}>
                {t.description}
              </div>
            )}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

function useToast() {
  const ctx = React.useContext(ToastContext);
  return ctx || (() => {});
}

/* ============================================================
   Small reusable primitives (local equivalents of the
   @/components/ui/* pieces: copy-button, copyable-field,
   scroll-area, tipover)
   ============================================================ */

function CopyButton({ value, size = 13 }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={async (e) => {
        e.stopPropagation();
        try { await navigator.clipboard.writeText(value); } catch { /* clipboard unavailable */ }
        setCopied(true);
        setTimeout(() => setCopied(false), 1200);
      }}
      title="Copy"
      style={{
        border: "none", background: "transparent", cursor: "pointer",
        color: copied ? COLORS.neon : COLORS.textFaint, fontSize: size,
        padding: 2, lineHeight: 1, transition: "color .15s",
      }}
      onMouseEnter={(e) => { if (!copied) e.currentTarget.style.color = COLORS.secondary; }}
      onMouseLeave={(e) => { if (!copied) e.currentTarget.style.color = COLORS.textFaint; }}
    >
      {copied ? "✓" : "⧉"}
    </button>
  );
}

function CopyableField({ label, value }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontFamily: MONO, fontSize: 10.5, padding: "5px 0" }}>
      <span style={{ color: COLORS.textDim }}>{label}</span>
      <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <span style={{ color: COLORS.text }}>{value}</span>
        <CopyButton value={String(value)} />
      </span>
    </div>
  );
}

function ScrollArea({ height, children, style }) {
  return (
    <div className="aura-scroll-area" style={{ height, overflowY: "auto", overflowX: "hidden", ...style }}>
      {children}
    </div>
  );
}

function Tipover({ label, children }) {
  const [open, setOpen] = useState(false);
  return (
    <span
      style={{ position: "relative", display: "inline-flex" }}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onClick={() => setOpen((o) => !o)}
    >
      {children}
      {open && (
        <span style={{
          position: "absolute", bottom: "calc(100% + 6px)", left: "50%", transform: "translateX(-50%)",
          background: "#03050A", border: `1px solid ${COLORS.secondaryDim}`, borderRadius: 6,
          padding: "5px 9px", fontFamily: MONO, fontSize: 10, color: COLORS.text, whiteSpace: "nowrap",
          boxShadow: `0 0 14px ${COLORS.secondaryDim}`, zIndex: 50, pointerEvents: "none",
        }}>
          {label}
        </span>
      )}
    </span>
  );
}

/* ---------- tiny markdown-lite renderer for free-form assistant text ---------- */

function MarkdownLite({ text }) {
  if (!text) return null;
  const blocks = text.split(/```/g);
  return (
    <>
      {blocks.map((block, i) => {
        if (i % 2 === 1) {
          const lines = block.split("\n");
          const lang = lines[0].trim();
          const code = (lang && lines.length > 1 ? lines.slice(1) : lines).join("\n");
          return (
            <pre key={i} style={{
              background: "#03050A", border: `1px solid ${COLORS.borderSoft}`, borderRadius: 8,
              padding: "10px 12px", overflowX: "auto", margin: "8px 0", fontFamily: MONO, fontSize: 12.5,
              color: COLORS.neon, lineHeight: 1.6,
            }}>
              <code>{code}</code>
            </pre>
          );
        }
        const lines = block.split("\n").filter((l, idx, arr) => !(l === "" && (idx === 0 || idx === arr.length - 1)));
        const nodes = [];
        let list = [];
        const flushList = (key) => {
          if (list.length) {
            nodes.push(<ul key={"ul" + key} style={{ margin: "4px 0 8px 18px", padding: 0 }}>{list}</ul>);
            list = [];
          }
        };
        lines.forEach((line, li) => {
          const bullet = line.match(/^\s*[-•]\s+(.*)/);
          const heading = line.match(/^(#{1,3})\s+(.*)/);
          if (bullet) {
            list.push(<li key={li} style={{ marginBottom: 3 }}>{inline(bullet[1])}</li>);
            return;
          }
          flushList(li);
          if (heading) {
            const level = heading[1].length;
            nodes.push(
              <div key={li} style={{
                fontFamily: MONO, letterSpacing: 0.6, color: COLORS.neon,
                fontSize: level === 1 ? 13.5 : level === 2 ? 12.5 : 11.5,
                fontWeight: 700, margin: "10px 0 4px", textTransform: "uppercase",
              }}>{inline(heading[2])}</div>
            );
          } else if (line.trim() === "") {
            nodes.push(<div key={li} style={{ height: 6 }} />);
          } else {
            nodes.push(<p key={li} style={{ margin: "2px 0", lineHeight: 1.65 }}>{inline(line)}</p>);
          }
        });
        flushList("end");
        return <React.Fragment key={i}>{nodes}</React.Fragment>;
      })}
    </>
  );
}

function inline(str) {
  const parts = str.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((p, i) => {
    if (p.startsWith("**") && p.endsWith("**")) return <strong key={i} style={{ color: COLORS.text }}>{p.slice(2, -2)}</strong>;
    if (p.startsWith("`") && p.endsWith("`")) return (
      <code key={i} style={{ background: "#0F1712", border: `1px solid ${COLORS.borderSoft}`, borderRadius: 4, padding: "1px 5px", fontFamily: MONO, fontSize: "0.92em", color: COLORS.secondary }}>{p.slice(1, -1)}</code>
    );
    return <React.Fragment key={i}>{p}</React.Fragment>;
  });
}

/* ---------- Header ---------- */

function TopBar({ modelName, mode, online, latency, agentsActive, debugMode, onToggleDebug, audioEnabled, onToggleAudio, onSwap }) {
  const now = useNow();
  const timeStr = now.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit" });

  const Stat = ({ label, value, accent }) => (
    <div style={{ display: "flex", flexDirection: "column", gap: 1 }}>
      <span style={{ fontFamily: MONO, fontSize: 8.5, letterSpacing: 1.4, color: COLORS.textFaint, textTransform: "uppercase" }}>{label}</span>
      <span style={{ fontFamily: MONO, fontSize: 12, color: accent || COLORS.text, fontWeight: 600 }}>{value}</span>
    </div>
  );

  return (
    <div style={{
      display: "flex", alignItems: "center", justifyContent: "space-between",
      padding: "12px 22px", borderBottom: `1px solid ${COLORS.borderGlass}`,
      background: "linear-gradient(180deg, rgba(8,14,26,0.75) 0%, rgba(5,7,13,0.85) 100%)",
      backdropFilter: "blur(14px)",
    }}>
      <div style={{ display: "flex", alignItems: "center", gap: 11 }}>
        <span style={{
          width: 7, height: 7, borderRadius: 999,
          background: online ? COLORS.neon : COLORS.danger,
          boxShadow: online ? `0 0 8px ${COLORS.neon}` : `0 0 8px ${COLORS.danger}`,
        }} />
        <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.15 }}>
          <span style={{ fontFamily: SANS, fontSize: 15, fontWeight: 700, letterSpacing: 1.5, color: COLORS.text }}>AURA</span>
          <span style={{ fontFamily: MONO, fontSize: 9, letterSpacing: 0.8, color: COLORS.textFaint, transform: "translateY(5px)" }}>Adaptive Unified Reasoning Agent</span>
        </div>
      </div>

      <div style={{ display: "flex", gap: 30, alignItems: "center" }}>
        <Stat label="Core" value={online ? "Online" : "Offline"} accent={online ? COLORS.neon : COLORS.danger} />
        <Stat label="Model" value={modelName} />
        <Stat label="Mode" value={mode} accent={mode === "Reasoning" ? COLORS.secondary : COLORS.neon} />
      </div>

      <div style={{ display: "flex", gap: 24, alignItems: "center" }}>
        <Stat label="Latency" value={latency != null ? `${latency}ms` : "—"} />
        <Stat label="Agents" value={`${agentsActive} Active`} />
        <Stat label="Time" value={timeStr} />
        <button
          onClick={onToggleDebug}
          style={{
            fontFamily: MONO, fontSize: 9.5, letterSpacing: 1, padding: "6px 11px", borderRadius: 6,
            border: `1px solid ${debugMode ? COLORS.warning : COLORS.border}`,
            background: debugMode ? "#2A210633" : "transparent",
            color: debugMode ? COLORS.warning : COLORS.textDim,
            cursor: "pointer",
          }}
        >
          DEBUG {debugMode ? "ON" : "OFF"}
        </button>
        {/* Audio toggle — controls whether AURA responses are spoken through
            the browser's Web Speech API (see speakOnPC). The preference persists
            across sessions via localStorage. */}
        <button
          onClick={onToggleAudio}
          title={audioEnabled ? "Audio is on — AURA responses will be spoken" : "Audio is off — responses are text-only"}
          style={{
            fontFamily: MONO, fontSize: 9.5, letterSpacing: 1, padding: "6px 11px", borderRadius: 6,
            border: `1px solid ${audioEnabled ? COLORS.neon : COLORS.border}`,
            background: audioEnabled ? "#0a2a1c33" : "transparent",
            color: audioEnabled ? COLORS.neon : COLORS.textFaint,
            cursor: "pointer",
          }}
        >
          Audio {audioEnabled ? "ON" : "OFF"}
        </button>
        <button
          onClick={onSwap}
          title="Swap to Notes / Workspace"
          aria-label="Swap HUD / Notes"
          className="aura-swap-btn"
          style={{
            width: 28, height: 28, borderRadius: "50%", padding: 0, overflow: "hidden",
            border: "1px solid rgba(255,255,255,0.12)", background: "#fff8f0",
            cursor: "pointer", display: "grid", placeItems: "center",
            transition: "transform 180ms ease, border-color 180ms ease, box-shadow 180ms ease",
          }}
          onMouseEnter={(e)=>{ e.currentTarget.style.transform="rotate(180deg)"; e.currentTarget.style.borderColor="#9a8cff"; e.currentTarget.style.boxShadow="0 0 12px rgba(154,140,255,0.35)"; }}
          onMouseLeave={(e)=>{ e.currentTarget.style.transform="rotate(0deg)"; e.currentTarget.style.borderColor="rgba(255,255,255,0.12)"; e.currentTarget.style.boxShadow="none"; }}
        >
          <img src="/swap.png" alt="Swap" style={{ width: "100%", height: "100%", objectFit: "cover", borderRadius: "50%" }} />
        </button>
      </div>
    </div>
  );
}

/* ---------- Sidebar section wrapper ---------- */

function SidebarSection({ title, children, onHeaderClick }) {
  return (
    <div style={{
      background: COLORS.panelGlass, backdropFilter: "blur(14px)",
      border: `1px solid ${COLORS.borderGlass}`, borderRadius: 12,
      padding: 13, marginBottom: 12, boxShadow: "0 1px 0 rgba(255,255,255,0.02) inset",
    }}>
      <div
        onClick={onHeaderClick}
        className="aura-panel-title"
        style={{
          marginBottom: 10, cursor: onHeaderClick ? "pointer" : "default", userSelect: "none",
          display: "flex", alignItems: "center", justifyContent: "space-between",
        }}
      >
        <span>{title.toUpperCase()}</span>
        {onHeaderClick && <span style={{ color: COLORS.textFaint, fontSize: "calc(var(--left-panel-font-size) * 0.78)" }}>↗</span>}
      </div>
      {children}
    </div>
  );
}

function MiniBar({ label, value, pct, color = COLORS.neon }) {
  return (
    <div style={{ marginBottom: 9 }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.78)", marginBottom: 3 }}>
        <span style={{ color: COLORS.textDim }}>{label}</span>
        <span style={{ color: COLORS.text }}>{value}</span>
      </div>
      <div style={{ height: 4, background: "#0E1712", borderRadius: 3, overflow: "hidden" }}>
        <div style={{
          height: "100%", width: `${clamp(pct, 0, 100)}%`,
          background: `linear-gradient(90deg, ${color}99, ${color})`,
          transition: "width 0.5s ease",
        }} />
      </div>
    </div>
  );
}

/* ---------- 1. System ---------- */

function SystemPanel({ metrics, apiOnline, onOpen }) {
  const gpuPct = metrics.gpu?.util_pct ?? 0;
  const vramUsed = ((metrics.gpu?.vram_used_mb ?? 0) / 1024).toFixed(1);
  const vramTotal = ((metrics.gpu?.vram_total_mb ?? 12288) / 1024).toFixed(0);
  const ramPct = metrics.ram_total_mb ? ((metrics.ram_used_mb ?? 0) / metrics.ram_total_mb) * 100 : (metrics.ram_pct ?? 49);
  const cpuPct = metrics.cpu_pct ?? 26;

  return (
    <SidebarSection title="System" onHeaderClick={() => onOpen()}>
      {!apiOnline && <div style={{ fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.72)", color: COLORS.warning, marginBottom: 8 }}>Local demo data — backend not reachable</div>}
      <MiniBar label={metrics.gpu?.name || "GPU"} value={`${gpuPct}%`} pct={gpuPct} color={COLORS.neon} />
      <MiniBar label="VRAM" value={`${vramUsed}/${vramTotal}GB`} pct={(vramUsed / vramTotal) * 100} color={COLORS.secondary} />
      <MiniBar label="RAM" value={`${ramPct.toFixed(0)}%`} pct={ramPct} color={COLORS.warning} />
      <MiniBar label="CPU" value={`${cpuPct}%`} pct={cpuPct} color={COLORS.textDim} />
      <div style={{ display: "flex", justifyContent: "space-between", marginTop: 4, fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.78)" }}>
        <span style={{ color: COLORS.textFaint }}>TOKENS/S</span>
        <span style={{ color: COLORS.neon, fontWeight: 700 }}>{(metrics.tokensPerSec ?? 40).toFixed ? (metrics.tokensPerSec ?? 40).toFixed(0) : metrics.tokensPerSec}</span>
      </div>
    </SidebarSection>
  );
}

/* ---------- 2. Memory ---------- */

function MemoryPanel({ stats, onOpen }) {
  return (
    <SidebarSection title="Memory">
      <div>
        <Row label="Sources" value={`${stats.indexed} files`} />
        <Row label="Memories" value={stats.memories.toLocaleString()} />
        <Row label="Vectors" value={stats.vectors.toLocaleString()} />
          <Row label="Last sync" value={formatLastSync(stats.lastSync)} last />
      </div>
      <button
        onClick={onOpen}
        className="aura-hover"
        style={{
          marginTop: 8, background: "transparent", border: "none", padding: 0,
          color: COLORS.secondary, fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.8)", letterSpacing: 0.5,
          cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 3,
          borderBottom: "1px solid transparent",
        }}
      >
        Memory →
      </button>
    </SidebarSection>
  );
}

function formatElapsed(ms) {
  if (ms == null || ms < 0) return "—";
  const totalSec = Math.floor(ms / 1000);
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function formatNumber(n) {
  return typeof n === "number" ? n.toLocaleString() : "—";
}

function statusDot(status) {
  const m = { idle:"○", working:"●", completed:"✓", failed:"✕", waiting:"◐", starting:"●", cancelled:"○" };
  return m[status] || "○";
}
function statusColor(status) {
  if (status==="working"||status==="starting") return COLORS.neon;
  if (status==="completed") return COLORS.neon;
  if (status==="failed") return COLORS.danger;
  if (status==="waiting") return COLORS.warning;
  return COLORS.textDim;
}
function continuationMessage(title, status) {
  const t = title || "this task";
  if (status==="working"||status==="starting") return `In the Claude task "${t}", check the current progress and continue from the latest unfinished step.`;
  if (status==="failed") return `Continue the Claude task "${t}". The previous attempt did not finish successfully. Diagnose the failure and continue the task.`;
  if (status==="waiting"||status==="cancelled") return `Resume the Claude task "${t}" from where it stopped.`;
  return `Continue the Claude task "${t}". Review its previous progress and continue from where Claude left off.`;
}

function ClaudePanel({ sessions, expandedId, onToggle, onContinue, onOpen, maxVisible=7 }) {
  const list = useMemo(() => {
    const arr = Object.values(sessions || {});
    arr.sort((a,b) => (b.updated_at||b.updatedAt||"").localeCompare(a.updated_at||a.updatedAt||""));
    return arr;
  }, [sessions]);
  if (!list.length) {
    return (
      <SidebarSection title="Claude" onHeaderClick={onOpen}>
        <div style={{ fontFamily: MONO, fontSize: 10.5, color: COLORS.textDim, textAlign:"center", padding:"10px 0 2px" }}>
          No Claude tasks yet
        </div>
        <div style={{ fontFamily: MONO, fontSize: 9.5, color: COLORS.textFaint, textAlign:"center", marginTop: 4, lineHeight:1.5 }}>
          Delegate a task to Claude<br/>and it will appear here.
        </div>
      </SidebarSection>
    );
  }
  const visible = list.slice(0, maxVisible);
  const hasMore = list.length > maxVisible;
  return (
    <SidebarSection title="Claude">
      <div style={{ display:"flex", flexDirection:"column" }}>
        {visible.map((s) => {
          const id = s.session_id || s.id;
          const title = s.title || s.name || "Claude task";
          const st = (s.status||"idle").toLowerCase();
          const expanded = expandedId === id;
          const dot = statusDot(st);
          return (
            <div key={id} style={{ padding:"2px 0" }}>
              <div style={{ display:"flex", alignItems:"center", gap:8, padding:"6px 4px", borderRadius:6, cursor:"pointer", background: expanded ? COLORS.neonFaint : "transparent", transition:"background .18s" }}
                onClick={() => onToggle(id)}
                role="button" tabIndex={0} aria-expanded={expanded}
                onKeyDown={(e)=>{ if(e.key==="Enter"||e.key===" "){ e.preventDefault(); onToggle(id);} }}
                onMouseEnter={(e)=>{ if(!expanded) e.currentTarget.style.background=COLORS.neonFaint; }}
                onMouseLeave={(e)=>{ if(!expanded) e.currentTarget.style.background="transparent"; }}>
                <span style={{ color: statusColor(st), fontFamily:MONO, fontSize:12, minWidth:14, textAlign:"center" }}>{dot}</span>
                <span style={{ flex:1, fontFamily:SANS, fontSize:12, color:COLORS.text, whiteSpace:"nowrap", overflow:"hidden", textOverflow:"ellipsis" }} title={title}>{title}</span>
                <button
                  onClick={(e)=>{ e.stopPropagation(); onContinue(s); }}
                  aria-label={`Continue task: ${title}`}
                  title={`Continue task: ${title}`}
                  style={{ border:"none", background:"transparent", cursor:"pointer", color:COLORS.textFaint, fontSize:16, lineHeight:1, padding:"2px 4px", borderRadius:4, flexShrink:0 }}
                  onMouseEnter={(e)=>e.currentTarget.style.color=COLORS.secondary}
                  onMouseLeave={(e)=>e.currentTarget.style.color=COLORS.textFaint}
                >↪</button>
              </div>
              <div style={{
                display:"grid",
                gridTemplateRows: expanded ? "1fr" : "0fr",
                opacity: expanded ? 1 : 0,
                transition: "grid-template-rows 220ms ease, opacity 180ms ease",
              }}>
                <div style={{ overflow:"hidden" }}>
                  <div style={{ marginLeft:14, padding:"6px 10px 8px 10px", borderLeft:`1px solid ${COLORS.borderSoft}`, display:"flex", flexDirection:"column", gap:3, marginTop:2, marginBottom:4 }}>
                    <div style={{ display:"flex", justifyContent:"space-between", fontFamily:MONO, fontSize:10.5 }}><span style={{color:COLORS.textDim}}>Status</span><span style={{color:COLORS.text}}>{dot} {st.charAt(0).toUpperCase()+st.slice(1)}</span></div>
                    <div style={{ display:"flex", justifyContent:"space-between", fontFamily:MONO, fontSize:10.5 }}><span style={{color:COLORS.textDim}}>Duration</span><span style={{color:COLORS.text}}>{s.duration_ms ? formatElapsed(s.duration_ms) : s.elapsedMs ? formatElapsed(s.elapsedMs) : "—"}</span></div>
                    <div style={{ display:"flex", justifyContent:"space-between", fontFamily:MONO, fontSize:10.5 }}><span style={{color:COLORS.textDim}}>Files</span><span style={{color:COLORS.text}}>{s.files_changed ? `${s.files_changed} changed${s.files && s.files.length===1 ? ` — ${s.files[0]}` : ""}` : (s.files && s.files.length ? s.files.join(", ") : "—")}</span></div>
                    <div style={{ display:"flex", justifyContent:"space-between", fontFamily:MONO, fontSize:10.5 }}><span style={{color:COLORS.textDim}}>Tests</span><span style={{color:COLORS.text}}>—</span></div>
                    <div style={{ fontFamily:MONO, fontSize:10, color:COLORS.textDim, marginTop:4 }}>Last action</div>
                    <div style={{ fontFamily:MONO, fontSize:10.5, color:COLORS.text, whiteSpace:"nowrap", overflow:"hidden", textOverflow:"ellipsis" }} title={s.last_action||s.lastAction||"—"}>{s.last_action||s.lastAction||"—"}</div>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
        {hasMore && (
          <div style={{ fontFamily:MONO, fontSize:10, color:COLORS.textFaint, textAlign:"center", padding:"6px 0 2px", letterSpacing:1 }}>~ More ~</div>
        )}
      </div>
    </SidebarSection>
  );
}

function Row({ label, value, last, onClick }) {
  return (
    <div onClick={onClick} style={{
      display: "flex", justifyContent: "space-between", fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.8)",
      padding: "5px 0", marginBottom: last ? 0 : 0, cursor: onClick ? "pointer" : "inherit",
    }}>
      <span style={{ color: COLORS.textDim }}>{label}</span>
      <span style={{ color: COLORS.text }}>{value}</span>
    </div>
  );
}

/* ---------- 3. Capabilities ---------- */

function CapabilityRow({ icon, label, status, active, onClick }) {
  return (
    <div
      onClick={onClick}
      style={{
        display: "flex", alignItems: "center", justifyContent: "space-between",
        padding: "6px 4px", borderRadius: 6, cursor: onClick ? "pointer" : "default", fontSize: "var(--left-panel-font-size)",
      }}
      onMouseEnter={(e) => onClick && (e.currentTarget.style.background = COLORS.neonFaint)}
      onMouseLeave={(e) => onClick && (e.currentTarget.style.background = "transparent")}
    >
      <span style={{ display: "flex", alignItems: "center", gap: 8, color: COLORS.text, fontFamily: SANS }}>
        <span>{icon}</span>{label}
      </span>
      <span style={{
        fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.72)", letterSpacing: 0.5,
        color: active ? COLORS.neon : COLORS.textFaint,
      }}>{status}</span>
    </div>
  );
}

function isReadyStatus(status) {
  const s = (status || "").toLowerCase();
  return s.startsWith("ready") || s.startsWith("online") || s.startsWith("active");
}

/* Tools registered for this session — under it, nested, the Skills that
   were built on top of those tools. Both lists are driven entirely by
   `tools` / `skills` (the live /system/capabilities payload passed down
   from AuraHUDInner); nothing here is a hardcoded count or name. */
function ToolsAndSkills({ tools, skills, onOpenTools, onOpenSkills }) {
  const registered = tools.registered ?? tools.count ?? 0;
  const loaded = skills.loaded ?? skills.count ?? 0;

  return (
    <div style={{ marginTop: 4 }}>

      {/* ---- Tools Summary ---- */}
      <div
        onClick={onOpenTools}
        style={{
          padding: "6px 4px",
          borderRadius: 6,
          cursor: onOpenTools ? "pointer" : "default"
        }}
        onMouseEnter={(e) =>
          onOpenTools && (e.currentTarget.style.background = COLORS.neonFaint)
        }
        onMouseLeave={(e) =>
          onOpenTools && (e.currentTarget.style.background = "transparent")
        }
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between"
          }}
        >
          <span
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              color: COLORS.text,
              fontFamily: SANS,
              fontSize: "var(--left-panel-font-size)"
            }}
          >
             ⚙ Tools
          </span>

          <span
            style={{
              fontFamily: MONO,
              fontSize: "calc(var(--left-panel-font-size) * 0.72)",
              letterSpacing: 0.5,
              color: registered > 0 ? COLORS.neon : COLORS.textFaint
            }}
          >
            Registered: {registered}
          </span>
        </div>
      </div>


      {/* ---- Skills Summary ---- */}
      <div
        onClick={onOpenSkills}
        style={{
          marginTop: 4,
          padding: "6px 4px",
          borderRadius: 6,
          cursor: onOpenSkills ? "pointer" : "default"
        }}
        onMouseEnter={(e) =>
          onOpenSkills && (e.currentTarget.style.background = COLORS.neonFaint)
        }
        onMouseLeave={(e) =>
          onOpenSkills && (e.currentTarget.style.background = "transparent")
        }
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between"
          }}
        >
          <span
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              color: COLORS.text,
              fontFamily: SANS,
              fontSize: "var(--left-panel-font-size)"
            }}
          >
            🧩 Skills
          </span>

          <span
            style={{
              fontFamily: MONO,
              fontSize: "calc(var(--left-panel-font-size) * 0.72)",
              letterSpacing: 0.5,
              color: loaded > 0 ? COLORS.neon : COLORS.textFaint
            }}
          >
            Loaded: {loaded}
          </span>
        </div>
      </div>

    </div>
  );
}

function CapabilitiesPanel({ items, tools, skills, status, onOpen, onOpenTools, onOpenSkills, onToolClick, onSkillClick }) {
  if (status === "loading") {
    return (
      <SidebarSection title="Capabilities">
        <div style={{ fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.8)", color: COLORS.textFaint }}>Connecting…</div>
      </SidebarSection>
    );
  }

  if (status === "error") {
    return (
      <SidebarSection title="Capabilities">
        <div style={{ fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.85)", color: COLORS.danger }}>⚠ AURA Core Offline</div>
      </SidebarSection>
    );
  }

  return (
    <SidebarSection title="Capabilities">
      {items.map((c) => (
        <CapabilityRow
          key={c.key}
          icon={c.icon}
          label={c.label}
          status={c.status}
          active={c.active}
          onClick={() => onOpen(c)}
        />
      ))}
      <ToolsAndSkills
        tools={tools}
        skills={skills}
        onOpenTools={onOpenTools}
        onOpenSkills={onOpenSkills}
      />
    </SidebarSection>
  );
}

/* ---------- 5. Health ---------- */

function HealthPanel({ checks, onOpen }) {
  return (
    <SidebarSection title="Health">
      {checks.map((c) => (
        <div key={c.label} style={{ display: "flex", justifyContent: "space-between", fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.8)", padding: "4px 0" }}>
          <span style={{ color: COLORS.textDim }}>{c.label}</span>
          <span style={{ color: c.ok ? COLORS.neon : COLORS.danger }}>{c.ok ? "✓" : "✕"}</span>
        </div>
      ))}
      <button
        onClick={onOpen}
        style={{
          width: "100%", marginTop: 9, padding: "7px 0", borderRadius: 6,
          border: `1px solid ${COLORS.border}`, background: "transparent",
          color: COLORS.neon, fontFamily: MONO, fontSize: "calc(var(--left-panel-font-size) * 0.78)", letterSpacing: 0.8, cursor: "pointer",
        }}
      >
        RUN FULL CHECK
      </button>
    </SidebarSection>
  );
}

/* ---------- AURA Core: real WebGL 3D orbital system (Three.js) ----------
   This uses raw Three.js + OrbitControls (both real npm packages — run
   `npm install three` in your project) rather than React Three Fiber/Drei,
   since R3F's declarative scene graph isn't something this environment can
   reliably resolve inside a single-file component. Raw Three.js managed
   through a ref + one mount effect is the same pattern R3F uses under the
   hood anyway, just written by hand.

   Two bugs this version fixes structurally, not just cosmetically:

   1. "Core becomes useless after the first message" / random full-HUD
      flashing — the previous version rendered a *separate* core instance
      inside the start screen and another inside the chat-active view. The
      instant you sent your first message, React swapped branches and threw
      away the whole WebGL context, then built a new one — that's the flash,
      and it's why interactions felt like they stopped working. The fix:
      exactly one <AuraCore3D> instance is ever mounted (see the root
      component below) — this component only re-sizes, it never remounts.

   2. Tipover text rotating with the sphere — fixed by never drawing the
      label in 3D at all. Hover/click is detected via raycasting, and the
      tooltip is a normal HTML element positioned by projecting the hovered
      orb's 3D position to 2D screen space every frame. Being a plain DOM
      element, it's physically incapable of rotating with the mesh. */

function statusVisual(status) {
  if (status === "online") return { color: 0x14EB67, glow: 0.85, opacity: 1 };
  if (status === "warning") return { color: 0xffb000, glow: 0.5, opacity: 0.8 };
  return { color: 0xF0170F, glow: 0.6, opacity: 0.35 }; // offline — dim, almost inactive
}

const STATE_COLOR_HEX = {
  idle: 0x4ea1ff,
  listening: 0x00ff9c,
  thinking: 0xffb000,
  searching_memory: 0x00e5ff,
  executing: 0xffb000,
  answering: 0xb98cff,
};
function stateColorHex(state) { return STATE_COLOR_HEX[state] ?? STATE_COLOR_HEX.idle; }

function stateLabel(state) {
  switch (state) {
    case "listening": return "LISTENING";
    case "thinking": return "ANALYZING…";
    case "searching_memory": return "SEARCHING MEMORY";
    case "executing": return "EXECUTING";
    case "answering": return "RESPONDING";
    default: return "IDLE";
  }
}

/* The 8 capability modules orbiting the core. Status is supplied by the
   caller, computed from real system state (see `capabilityStatus` in the
   root component) — nothing here is hardcoded to "online". */
const ORBIT_CAPABILITIES = [
  { id: "memory", label: "MEMORY", radius: 3.1, tilt: 0.15, speed: 0.42, color: 0x00e5ff },
  { id: "models", label: "MODELS", radius: 3.6, tilt: -0.35, speed: 0.31, color: 0x00ff9c },
  { id: "voice", label: "VOICE", radius: 4.1, tilt: 0.55, speed: 0.26, color: 0xb98cff },
  { id: "vision", label: "VISION", radius: 3.3, tilt: -0.6, speed: 0.36, color: 0x4ea1ff },
  { id: "agents", label: "AGENTS", radius: 3.8, tilt: -0.15, speed: 0.28, color: 0xffb000 },
  { id: "automation", label: "AUTOMATION", radius: 4.7, tilt: 0.4, speed: 0.19, color: 0x00e5ff },
  { id: "system", label: "SYSTEM", radius: 3.0, tilt: -0.45, speed: 0.48, color: 0x4ea1ff },
];

function AuraCore3D({ state, activeSatellites, capabilityStatus, onCapabilityClick, onCoreClick, selectedOrbId, focusMode, size = 320 }) {
  const mountRef = useRef(null);
  const tooltipRef = useRef(null);
  const tooltipDotRef = useRef(null);
  const tooltipLabelRef = useRef(null);
  const tooltipStatusRef = useRef(null);

  // Always-current refs so the single, never-recreated animation loop and
  // click handler can read live props without the mount effect depending
  // on them (which would tear down and rebuild the WebGL context on every
  // state change — exactly the kind of remount that caused the flashing).
  const stateRef = useRef(state);
  const statusRef = useRef(capabilityStatus);
  const activeRef = useRef(activeSatellites);
  const clickRef = useRef(onCapabilityClick);
  const coreClickRef = useRef(onCoreClick);
  const selectedRef = useRef(selectedOrbId);
  const focusRef = useRef(focusMode);
  useEffect(() => { stateRef.current = state; }, [state]);
  useEffect(() => { statusRef.current = capabilityStatus; }, [capabilityStatus]);
  useEffect(() => { activeRef.current = activeSatellites; }, [activeSatellites]);
  useEffect(() => { clickRef.current = onCapabilityClick; }, [onCapabilityClick]);
  useEffect(() => { coreClickRef.current = onCoreClick; }, [onCoreClick]);
  useEffect(() => { selectedRef.current = selectedOrbId; }, [selectedOrbId]);
  useEffect(() => { focusRef.current = focusMode; }, [focusMode]);

  // ---- scene setup: runs exactly once for the lifetime of this component ----
  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    let disposed = false;
    let frameId;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
    camera.position.set(0, 2.2, 11);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    mount.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = false;
    controls.minDistance = 6;
    controls.maxDistance = 22;
    controls.autoRotate = true;
    controls.autoRotateSpeed = 0.6;

    scene.add(new THREE.AmbientLight(0x1a2438, 1.4));
    const coreLight = new THREE.PointLight(stateColorHex(stateRef.current), 6, 30);
    coreLight.position.set(0, 0, 0);
    scene.add(coreLight);

    // ---- central core ----
    const coreGeo = new THREE.SphereGeometry(1.35, 48, 48);
    const coreMat = new THREE.MeshStandardMaterial({
      color: stateColorHex(stateRef.current), emissive: stateColorHex(stateRef.current),
      emissiveIntensity: 1.1, roughness: 0.25, metalness: 0.35, transparent: true, opacity: 0.92,
    });
    const core = new THREE.Mesh(coreGeo, coreMat);
    scene.add(core);

    const coreGlow = new THREE.Mesh(
      new THREE.SphereGeometry(1.35, 32, 32),
      new THREE.MeshBasicMaterial({ color: stateColorHex(stateRef.current), transparent: true, opacity: 0.14, side: THREE.BackSide })
    );
    coreGlow.scale.setScalar(1.6);
    scene.add(coreGlow);

    // ---- orbiting capability modules ----
    const orbGroup = new THREE.Group();
    scene.add(orbGroup);
    const orbs = ORBIT_CAPABILITIES.map((c) => {
      const geo = new THREE.SphereGeometry(0.32, 24, 24);
      const mat = new THREE.MeshStandardMaterial({
        color: c.color, emissive: c.color, emissiveIntensity: 0.6, roughness: 0.35, metalness: 0.2,
        transparent: true, opacity: 0.4,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.userData.capId = c.id;
      orbGroup.add(mesh);

      // faint orbit ring so the "planet" reads as being on a track
      const ringGeo = new THREE.RingGeometry(c.radius - 0.008, c.radius + 0.008, 64);
      const ringMat = new THREE.MeshBasicMaterial({ color: 0x3a4656, transparent: true, opacity: 0.25, side: THREE.DoubleSide });
      const ring = new THREE.Mesh(ringGeo, ringMat);
      ring.rotation.x = Math.PI / 2 + c.tilt;
      scene.add(ring);

      return { ...c, mesh, theta: Math.random() * Math.PI * 2 };
    });

    // ---- ambient signal particles + trails (adapted from the reference:
    // fewer of them, since this needs to run comfortably on a laptop GPU,
    // not just a demo page) ----
    const numberOfSignals = 60;
    const trailLength = 22;
    const signals = [];
    for (let i = 0; i < numberOfSignals; i++) {
      const signalMesh = new THREE.Mesh(
        new THREE.SphereGeometry(0.035, 6, 6),
        new THREE.MeshBasicMaterial({ color: 0x00e5ff, transparent: true, opacity: 0.75 })
      );
      scene.add(signalMesh);

      const trailPositions = new Float32Array(trailLength * 3).fill(0);
      const trailGeometry = new THREE.BufferGeometry();
      trailGeometry.setAttribute("position", new THREE.BufferAttribute(trailPositions, 3));
      const trailMaterial = new THREE.LineBasicMaterial({ color: 0x00e5ff, transparent: true, opacity: 0.28 });
      const trail = new THREE.Line(trailGeometry, trailMaterial);
      scene.add(trail);

      signals.push({
        mesh: signalMesh, trail, trailPositions,
        velocity: Math.random() * 0.014 + 0.006,
        radius: Math.random() * 0.9 + 1.9,
        theta: Math.random() * Math.PI * 2,
        phi: Math.random() * Math.PI,
        inclination: Math.random() * Math.PI * 2,
        inclinationVelocity: Math.random() * 0.004 - 0.002,
      });
    }

    // ---- raycasting for hover + click on capability orbs only ----
    const raycaster = new THREE.Raycaster();
    const pointerNDC = new THREE.Vector2(-10, -10);
    let hoveredMesh = null;

    function updateTooltip(mesh) {
      const el = tooltipRef.current;
      if (!el) return;
      if (!mesh) { el.style.display = "none"; return; }
      const c = ORBIT_CAPABILITIES.find((x) => x.id === mesh.userData.capId);
      const status = statusRef.current[mesh.userData.capId] || "offline";
      const v = statusVisual(status);
      if (tooltipLabelRef.current) tooltipLabelRef.current.textContent = c.label;
      if (tooltipStatusRef.current) { tooltipStatusRef.current.textContent = status.toUpperCase(); tooltipStatusRef.current.style.color = `#${v.color.toString(16).padStart(6, "0")}`; }
      if (tooltipDotRef.current) tooltipDotRef.current.style.background = `#${v.color.toString(16).padStart(6, "0")}`;
      el.style.display = "block";
    }

    function pointerToNDC(e) {
      const rect = renderer.domElement.getBoundingClientRect();
      pointerNDC.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointerNDC.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    }

    function onPointerMove(e) {
      pointerToNDC(e);
      raycaster.setFromCamera(pointerNDC, camera);
      const hits = raycaster.intersectObjects(orbGroup.children, false);
      const hit = hits[0]?.object || null;
      if (hit !== hoveredMesh) {
        hoveredMesh = hit;
        updateTooltip(hoveredMesh);
      }
      if (hit) {
        renderer.domElement.style.cursor = "pointer";
      } else {
        const coreHit = raycaster.intersectObject(core, false)[0];
        renderer.domElement.style.cursor = coreHit ? "pointer" : "grab";
      }
    }

    function onClick(e) {
      pointerToNDC(e);
      raycaster.setFromCamera(pointerNDC, camera);
      const hits = raycaster.intersectObjects(orbGroup.children, false);
      const hit = hits[0]?.object;
      if (hit) { clickRef.current?.(hit.userData.capId); return; }
      // No orb hit — check whether the core sphere itself was clicked, which
      // toggles Focus Mode (see onCoreClick in the root component).
      const coreHit = raycaster.intersectObject(core, false)[0];
      if (coreHit) coreClickRef.current?.();
    }

    renderer.domElement.addEventListener("pointermove", onPointerMove);
    renderer.domElement.addEventListener("click", onClick);
    renderer.domElement.addEventListener("pointerleave", () => { hoveredMesh = null; updateTooltip(null); });

    // ---- resize handling (updates the existing context, never rebuilds it) ----
    function applySize() {
      const w = mount.clientWidth || size;
      const h = mount.clientHeight || size;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    }
    applySize();
    const resizeObserver = new ResizeObserver(applySize);
    resizeObserver.observe(mount);

    const vProj = new THREE.Vector3();

    function animate() {
      if (disposed) return;
      frameId = requestAnimationFrame(animate);
      const s = stateRef.current;
      const busy = s !== "idle";
      const color = stateColorHex(s);

      coreLight.color.setHex(color);
      coreMat.color.setHex(color);
      coreMat.emissive.setHex(color);
      coreGlow.material.color.setHex(color);
      const pulse = 1 + Math.sin(performance.now() * (busy ? 0.006 : 0.0018)) * (busy ? 0.06 : 0.03);
      core.scale.setScalar(pulse);
      core.rotation.y += busy ? 0.01 : 0.003;
      controls.autoRotateSpeed = busy ? 1.4 : 0.6;

      orbs.forEach((o) => {
        o.theta += o.speed * (busy ? 0.02 : 0.01);
        const bx = o.radius * Math.cos(o.theta);
        const bz = o.radius * Math.sin(o.theta);
        o.mesh.position.set(bx, bz * Math.sin(o.tilt), bz * Math.cos(o.tilt));
        o.mesh.rotation.y += 0.03;
        const active = activeRef.current?.has(o.id);
        const status = active ? "online" : (statusRef.current[o.id] || "offline");
        const v = statusVisual(status);
        o.mesh.material.color.setHex(v.color);
        o.mesh.material.emissive.setHex(v.color);
        const selected = selectedRef.current;
        const isSelected = selected === o.id;
        const dim = focusRef.current && selected && !isSelected;
        o.mesh.material.emissiveIntensity = isSelected ? 1.6 : dim ? v.glow * 0.35 : active ? 1.3 : v.glow;
        o.mesh.material.opacity = isSelected ? 1 : dim ? v.opacity * 0.3 : active ? 1 : v.opacity;
        const scale = isSelected ? 1.6 : active ? 1.35 : 1;
        o.mesh.scale.setScalar(scale);
      });

      signals.forEach((sig) => {
        sig.theta += sig.velocity;
        sig.inclination += sig.inclinationVelocity * Math.random() * 0.3;
        const x = sig.radius * Math.sin(sig.phi) * Math.cos(sig.theta);
        const y = sig.radius * Math.cos(sig.phi);
        const z = sig.radius * Math.sin(sig.phi) * Math.sin(sig.theta);
        sig.mesh.position.x = x * Math.cos(sig.inclination) - z * Math.sin(sig.inclination);
        sig.mesh.position.y = y + x * 0.3;
        sig.mesh.position.z = x * Math.sin(sig.inclination) + z * Math.cos(sig.inclination);

        const arr = sig.trail.geometry.attributes.position.array;
        arr.copyWithin(3, 0);
        arr[0] = sig.mesh.position.x; arr[1] = sig.mesh.position.y; arr[2] = sig.mesh.position.z;
        sig.trail.geometry.attributes.position.needsUpdate = true;
        sig.mesh.material.color.setHex(color);
        sig.trail.material.color.setHex(color);
      });

      if (hoveredMesh && tooltipRef.current) {
        vProj.setFromMatrixPosition(hoveredMesh.matrixWorld);
        vProj.project(camera);
        const rect = mount.getBoundingClientRect();
        const x = (vProj.x * 0.5 + 0.5) * rect.width;
        const y = (-vProj.y * 0.5 + 0.5) * rect.height;
        tooltipRef.current.style.transform = `translate(${x}px, ${y}px) translate(-50%, -130%)`;
      }

      controls.update();
      renderer.render(scene, camera);
    }
    animate();

    return () => {
      disposed = true;
      cancelAnimationFrame(frameId);
      resizeObserver.disconnect();
      renderer.domElement.removeEventListener("pointermove", onPointerMove);
      renderer.domElement.removeEventListener("click", onClick);
      controls.dispose();
      renderer.dispose();
      scene.traverse((obj) => {
        if (obj.geometry) obj.geometry.dispose();
        if (obj.material) { if (Array.isArray(obj.material)) obj.material.forEach((m) => m.dispose()); else obj.material.dispose(); }
      });
      if (mount.contains(renderer.domElement)) mount.removeChild(renderer.domElement);
    };
    // Intentionally empty — this scene is built exactly once and lives for
    // the component's whole lifetime. Everything that changes over time
    // (state, status, size) flows in through refs and ResizeObserver, not
    // through a dependency that would tear the WebGL context down.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div style={{ width: "100%", height: "100%", position: "relative" }}>
      <div ref={mountRef} style={{ width: "100%", height: "100%", cursor: "grab" }} />
      <div
        ref={tooltipRef}
        style={{
          position: "absolute", left: 0, top: 0, display: "none", pointerEvents: "none",
          background: "rgba(6,10,18,0.94)", backdropFilter: "blur(6px)",
          border: "1px solid rgba(140,180,255,0.14)", borderRadius: 8, padding: "8px 12px",
          whiteSpace: "nowrap", boxShadow: "0 10px 26px rgba(0,0,0,0.5)", zIndex: 45, textAlign: "center",
        }}
      >
        <div ref={tooltipLabelRef} style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: 1.6, color: COLORS.text, marginBottom: 4 }} />
        <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 5, fontFamily: MONO, fontSize: 10 }}>
          <span ref={tooltipDotRef} style={{ width: 6, height: 6, borderRadius: "50%", display: "inline-block" }} />
          <span ref={tooltipStatusRef} style={{ letterSpacing: 1 }} />
        </div>
      </div>
    </div>
  );
}

function ThinkingBar() {
  const [n, setN] = useState(2);
  useEffect(() => {
    const id = setInterval(() => setN((v) => (v % 9) + 1), 260);
    return () => clearInterval(id);
  }, []);
  return (
    <span style={{ fontFamily: MONO, fontSize: 11, color: COLORS.textDim, letterSpacing: 1 }}>
      {"▰".repeat(n)}{"░".repeat(9 - n)}
    </span>
  );
}

/* ---------- Shimmer typing indicator (ChatGPT-style "AURA is thinking…") ---------- */

const THINKING_PHRASES = ["AURA is thinking…", "Analyzing request…", "Processing information…", "Generating response…", "Almost complete…"];

function ShimmerText() {
  const [i, setI] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setI((v) => (v + 1) % THINKING_PHRASES.length), 1400);
    return () => clearInterval(id);
  }, []);
  return (
    <span
      style={{
        fontFamily: SANS, fontSize: 13, letterSpacing: 0.2,
        background: `linear-gradient(90deg, ${COLORS.textFaint} 0%, ${COLORS.text} 50%, ${COLORS.textFaint} 100%)`,
        backgroundSize: "200% 100%", WebkitBackgroundClip: "text", backgroundClip: "text", color: "transparent",
        animation: "aura-shimmer 1.6s linear infinite",
      }}
    >
      {THINKING_PHRASES[i]}
      <style>{`@keyframes aura-shimmer { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }`}</style>
    </span>
  );
}

/* ---------- Activity (collapsible reasoning) block ---------- */

function ActivityBlock({ activity }) {
  const [open, setOpen] = useState(activity.status === "working");
  useEffect(() => {
    if (activity.status === "done") {
      const t = setTimeout(() => setOpen(false), 900);
      return () => clearTimeout(t);
    }
  }, [activity.status]);

  const summary = activity.status === "working"
    ? "Working"
    : (activity.summary || activity.steps[activity.steps.length - 1] || "Done");

  return (
    <div style={{
      border: `1px solid ${COLORS.borderSoft}`, borderRadius: 8, marginBottom: 8,
      background: "#070B10", overflow: "hidden",
    }}>
      <div
        onClick={() => setOpen((o) => !o)}
        style={{
          display: "flex", alignItems: "center", gap: 7, padding: "8px 11px", cursor: "pointer",
          fontFamily: MONO, fontSize: 10.5, color: COLORS.textDim,
        }}
      >
        <span style={{ color: COLORS.textFaint, transform: open ? "rotate(90deg)" : "none", transition: "transform 0.15s" }}>▶</span>
        {activity.status === "working" && <span style={{ color: COLORS.neon }}>●</span>}
        <span style={{ color: activity.status === "working" ? COLORS.neon : COLORS.textDim }}>
          {open ? "Working" : summary}
        </span>
      </div>
      {open && (
        <div style={{ padding: "0 13px 10px 30px", fontFamily: SANS, fontSize: 11.5, color: COLORS.textDim, lineHeight: 1.8 }}>
          {activity.steps.map((s, i) => <div key={i}>{s}</div>)}
        </div>
      )}
    </div>
  );
}

/* ---------- Report cards ---------- */

/* ---------- Word-by-word reveal ----------
   Used for each report's plain-language summary line, so a report feels
   generated rather than instantly dumped on screen. The structured rows
   below it (sensor status, health checks, etc.) still render immediately —
   typing out a table row by row would just look broken, not alive. */
function RevealText({ text, speedMs = 55, onTick, style }) {
  const words = useMemo(() => text.split(" "), [text]);
  const [count, setCount] = useState(0);

  useEffect(() => {
    setCount(0);
    if (!words.length) return;
    let i = 0;
    const id = setInterval(() => {
      i += 1;
      setCount(i);
      onTick?.();
      if (i >= words.length) clearInterval(id);
    }, speedMs);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);

  const done = count >= words.length;
  return (
    <div style={style}>
      {words.slice(0, count).join(" ")}
      {!done && <span style={{ opacity: 0.5 }}>▌</span>}
    </div>
  );
}

function ReportCard({ title, children, copyText, summary, onRevealTick }) {
  return (
    <div style={{
      border: `1px solid ${COLORS.borderGlass}`, borderRadius: 12, padding: 14,
      background: COLORS.panelGlass, backdropFilter: "blur(14px)", maxWidth: 440,
    }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
        <div style={{ fontFamily: MONO, fontSize: 10, letterSpacing: 1.6, color: COLORS.neon }}>{title}</div>
        {copyText && <CopyButton value={copyText} />}
      </div>
      {summary && (
        <RevealText
          text={summary}
          onTick={onRevealTick}
          style={{ fontFamily: SANS, fontSize: 12.5, color: COLORS.text, lineHeight: 1.55, marginBottom: 12 }}
        />
      )}
      {children}
    </div>
  );
}

function MemoryReportCard({ data, onRevealTick }) {
  const copyText = `AURA Memory Report\nTotal memories: ${data.total}\n\n` +
    data.recent.map((m, i) => `${i + 1}. ${m.title} — ${m.date}${m.snippet ? `\n   "${m.snippet}"` : ""}`).join("\n");
  return (
    <ReportCard title="MEMORY REPORT" copyText={copyText} summary={data.summary} onRevealTick={onRevealTick}>
      <div style={{ display: "flex", justifyContent: "space-between", fontFamily: MONO, fontSize: 10.5, color: COLORS.textDim, marginBottom: 10 }}>
        <span>Total memories</span>
        <span style={{ color: COLORS.text, fontWeight: 700 }}>{data.total}</span>
      </div>
      <div style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: 1, color: COLORS.textFaint, marginBottom: 6 }}>LATEST SOURCES</div>
      <ScrollArea height={data.recent.length > 4 ? 168 : undefined} style={{ marginBottom: 10 }}>
        {data.recent.map((m, i) => (
          <div key={i} style={{ display: "flex", gap: 10, marginBottom: 9, alignItems: "flex-start" }}>
            <span style={{ fontFamily: MONO, fontSize: 11, color: COLORS.neon, minWidth: 14 }}>✓</span>
            <div style={{ flex: 1 }}>
              <div style={{ fontFamily: SANS, fontSize: 12.5, color: COLORS.text }}>{m.title}</div>
              <div style={{ fontFamily: MONO, fontSize: 9.5, color: COLORS.textFaint }}>Updated: {m.date}</div>
              {m.snippet && <div style={{ fontFamily: SANS, fontSize: 11, color: COLORS.textDim, marginTop: 3, fontStyle: "italic" }}>"{m.snippet}"</div>}
            </div>
          </div>
        ))}
      </ScrollArea>
    </ReportCard>
  );
}

function HealthReportCard({ data, summary, onRevealTick }) {
  return (
    <ReportCard title="HEALTH CHECK" summary={summary} onRevealTick={onRevealTick}>
      {data.map((c) => (
        <div key={c.label} style={{ display: "flex", justifyContent: "space-between", fontFamily: MONO, fontSize: 11, padding: "4px 0" }}>
          <span style={{ color: COLORS.textDim }}>{c.label}</span>
          <span style={{ color: c.ok ? COLORS.neon : COLORS.danger }}>{c.ok ? "✓ " + (c.detail || "OK") : "✕ " + (c.detail || "Unreachable")}</span>
        </div>
      ))}
    </ReportCard>
  );
}

function CapabilityReportCard({ data, onRevealTick }) {
  return (
    <ReportCard title={`${data.label.toUpperCase()} · DETAILS`} summary={data.detail} onRevealTick={onRevealTick}>
      <Row label="Status" value={data.status} />
    </ReportCard>
  );
}

function ToolsReportCard({ data, onRevealTick }) {
  const items = data.items || [];
  const copyText = `AURA Tools Report\nRegistered: ${data.registered}\n\n` +
    items.map((t, i) => `${i + 1}. ${t.display_name || t.name} — ${t.display_status || t.status}${(t.purpose || t.description) ? `\n   ${t.purpose || t.description}` : ""}`).join("\n");
  return (
    <ReportCard
      title="TOOLS REPORT"
      copyText={copyText}
      summary={`${data.registered} tool${data.registered === 1 ? "" : "s"} registered for this session.`}
      onRevealTick={onRevealTick}
    >
      <ScrollArea height={items.length > 5 ? 200 : undefined}>
        {items.map((t) => (
          <div key={t.name} style={{ marginBottom: 9 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontFamily: MONO, fontSize: 11 }}>
              <span style={{ color: COLORS.text }}>✓ {t.display_name || t.name}</span>
              <span style={{ color: isReadyStatus(t.display_status || t.status) ? COLORS.neon : COLORS.textFaint }}>{t.display_status || t.status}</span>
            </div>
            {(t.purpose || t.description) && (
              <div style={{ fontFamily: SANS, fontSize: 11, color: COLORS.textDim, marginTop: 2 }}>{t.purpose || t.description}</div>
            )}
          </div>
        ))}
        {items.length === 0 && <div style={{ fontFamily: MONO, fontSize: 11, color: COLORS.textFaint }}>No tools registered.</div>}
      </ScrollArea>
    </ReportCard>
  );
}

function SkillsReportCard({ data, onRevealTick }) {
  const items = data.items || [];
  const copyText = `AURA Skills Report\nLoaded: ${data.loaded}\n\n` +
    items.map((s, i) => `${i + 1}. ${s.name} — ${s.display_status || s.status}${(s.purpose || s.description) ? `\n   ${s.purpose || s.description}` : ""}\n   Tools: ${s.tools && s.tools.length ? s.tools.join(", ") : "None"}`).join("\n");
  return (
    <ReportCard
      title="SKILLS REPORT"
      copyText={copyText}
      summary={`${data.loaded} skill${data.loaded === 1 ? "" : "s"} loaded, built on top of the registered tools.`}
      onRevealTick={onRevealTick}
    >
      <ScrollArea height={items.length > 4 ? 200 : undefined}>
        {items.map((s) => (
          <div key={s.name} style={{ marginBottom: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontFamily: MONO, fontSize: 11 }}>
              <span style={{ color: COLORS.text }}>✓ {s.name}</span>
              <span style={{ color: isReadyStatus(s.display_status || s.status) ? COLORS.neon : COLORS.textFaint }}>{s.display_status || s.status}</span>
            </div>
            {(s.purpose || s.description) && (
              <div style={{ fontFamily: SANS, fontSize: 11, color: COLORS.textDim, marginTop: 2 }}>{s.purpose || s.description}</div>
            )}
            <div style={{ fontFamily: MONO, fontSize: 10, color: COLORS.textFaint, marginTop: 3 }}>
              Tools: {s.tools && s.tools.length ? s.tools.join(", ") : "None"}
            </div>
          </div>
        ))}
        {items.length === 0 && <div style={{ fontFamily: MONO, fontSize: 11, color: COLORS.textFaint }}>No skills loaded.</div>}
      </ScrollArea>
    </ReportCard>
  );
}

function ClarificationCard({ data, onAnswer, onRevealTick }) {
  const safeData = data && typeof data === "object" ? data : {};
  const question = safeData.question || "Which one did you mean?";
  const options = Array.isArray(safeData.options) ? safeData.options : Array.isArray(safeData.matches) ? safeData.matches.map(m => ({ id: m.id, label: `${m.title || ""} — ${m.location || ""}`.trim() })) : [];
  const allowFree = safeData.allow_free_text !== false;
  const clarificationId = safeData.clarification_id || safeData.resume_context?.clarification_id || "";
  const [resolved, setResolved] = useState(false);
  const [selectedLabel, setSelectedLabel] = useState("");
  const handleAnswer = (val, label) => {
    if (resolved) return;
    setResolved(true);
    setSelectedLabel(label || val);
    const payload = clarificationId ? `__clarification__:${clarificationId}:${val}` : val;
    onAnswer && onAnswer(payload);
  };
  if (resolved) {
    return (
      <ReportCard title="CLARIFICATION REQUIRED" copyText={question} summary={undefined} onRevealTick={onRevealTick}>
        <div style={{ fontFamily: SANS, fontSize: 12.5, color: COLORS.text, lineHeight: 1.5, marginBottom: 10 }}>{question}</div>
        <div style={{ padding: "10px 12px", borderRadius: 8, border: `1px solid ${COLORS.neonDim}`, background: "rgba(13,220,141,0.08)", color: COLORS.neon, fontFamily: MONO, fontSize: 11, textAlign: "center" }}>
          RESOLVED — {selectedLabel} selected
        </div>
        <div style={{ fontFamily: MONO, fontSize: 9, color: COLORS.textFaint, textAlign: "center", marginTop: 8 }}>This clarification is no longer active.</div>
      </ReportCard>
    );
  }
  return (
    <ReportCard title="CLARIFICATION REQUIRED" copyText={question} summary={undefined} onRevealTick={onRevealTick}>
      <div style={{ fontFamily: SANS, fontSize: 12.5, color: COLORS.text, lineHeight: 1.5, marginBottom: 12 }}>{question}</div>
      <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 10 }}>
        {options.map((opt, idx) => {
          const label = opt.label || opt.title || opt.id || `Option ${idx+1}`;
          const jid = opt.id || "";
          const val = jid || String(idx+1);
          return (
            <button key={jid || idx} type="button" disabled={resolved} onClick={() => handleAnswer(val, label)}
              style={{ textAlign: "left", padding: "10px 12px", borderRadius: 8, border: `1px solid ${COLORS.secondaryDim}`, background: resolved ? "rgba(0,229,255,0.03)" : "rgba(0,229,255,0.06)", color: resolved ? COLORS.textFaint : COLORS.text, fontFamily: SANS, fontSize: 12, cursor: resolved ? "default" : "pointer", opacity: resolved ? 0.6 : 1 }}>
              <span style={{ fontFamily: MONO, fontSize: 10, color: COLORS.secondary, marginRight: 8 }}>{idx+1}.</span>{label}
              {jid && <span style={{ fontFamily: MONO, fontSize: 9, color: COLORS.textFaint, marginLeft: 8 }}>({jid})</span>}
            </button>
          );
        })}
      </div>
      {allowFree && <div style={{ fontFamily: MONO, fontSize: 9, color: COLORS.textFaint, textAlign: "center", marginBottom: 6 }}>You can also type another answer.</div>}
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        <button type="button" disabled={resolved} onClick={() => handleAnswer("cancel", "cancel")}
          style={{ flex: 1, padding: "7px 0", borderRadius: 6, border: `1px solid ${COLORS.border}`, background: "transparent", color: COLORS.textDim, fontFamily: MONO, fontSize: 10, cursor: resolved ? "default" : "pointer", opacity: resolved ? 0.6 : 1 }}>
          Cancel
        </button>
      </div>
    </ReportCard>
  );
}

/* ---------- Chat message ---------- */

function FeedbackButtons({ onFeedback }) {
  const [given, setGiven] = useState(null);
  const send = (val) => { setGiven(val); onFeedback?.(val); };
  const btnStyle = (active) => ({
    border: "none", background: "transparent", cursor: "pointer", fontSize: 12.5,
    padding: 2, opacity: active ? 1 : 0.55, filter: active ? "none" : "grayscale(1)",
  });
  return (
    <span style={{ display: "inline-flex", gap: 4, marginLeft: 6 }}>
      <button onClick={() => send("up")} title="Good response" style={btnStyle(given === "up")}>👍</button>
      <button onClick={() => send("down")} title="Bad response" style={btnStyle(given === "down")}>👎</button>
    </span>
  );
}

function ChatMessage({ m, onFeedback, onRevealTick, onAnswer }) {
  const isUser = m.role === "user";
  const isEmptyStreaming = !isUser && m.kind !== "report" && m.streaming && !m.text;
  // Hide empty assistant text bubbles (e.g. placeholder left after a structured report)
  if (!isUser && m.kind !== "report" && !m.text && !m.streaming) {
    return null;
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: isUser ? "flex-end" : "flex-start", marginBottom: 18 }}>
      {!isUser && m.activity && <ActivityBlock activity={m.activity} />}
      {!isUser && !m.activity && m.kind !== "report" && (
        <div style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: 1.6, color: COLORS.textFaint, marginBottom: 5 }}>AURA</div>
      )}
      {m.kind === "report" ? (
        <ReportRenderer type={m.reportType} data={m.reportData} onRevealTick={onRevealTick} onAnswer={onAnswer} />
      ) : isEmptyStreaming ? (
        <ShimmerText />
      ) : (
          <div style={{
            maxWidth: "82%", fontFamily: SANS, fontSize: 13.5, lineHeight: 1.65,
            padding: isUser ? "9px 14px" : "11px 16px",
            borderRadius: isUser ? 10 : 8,
            background: isUser ? COLORS.panelRaised : COLORS.panelGlass,
            border: isUser ? `1px solid ${COLORS.border}` : `1px solid ${COLORS.borderGlass}`,
            color: COLORS.text,
          }}>
          {isUser ? m.text : <MarkdownLite text={m.text} />}
          {m.streaming && <span style={{ opacity: 0.5 }}>▌</span>}
          {!isUser && !m.streaming && m.text && (
            <div style={{ marginTop: 6, display: "flex", alignItems: "center" }}>
              <CopyButton value={m.text} />
              <FeedbackButtons onFeedback={(v) => onFeedback?.(m.id, v)} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

class ReportErrorBoundary extends React.Component {
  constructor(props) { super(props); this.state = { hasError: false, error: null }; }
  static getDerivedStateFromError(error) { return { hasError: true, error }; }
  componentDidCatch(error, info) { console.error("Report render error", error, info); }
  render() {
    if (this.state.hasError) {
      return (
        <div style={{ border: `1px solid ${COLORS.danger}55`, borderRadius: 8, padding: 12, background: "#2a1a1a", fontFamily: MONO, fontSize: 11, color: COLORS.danger }}>
          Report failed to render: {String(this.state.error?.message || this.state.error)}
        </div>
      );
    }
    return this.props.children;
  }
}

function ReportRenderer({ type, data, onRevealTick, onAnswer }) {
  const content = (() => {
    if (type === "memory") return <MemoryReportCard data={data} onRevealTick={onRevealTick} />;
    if (type === "health") return <HealthReportCard data={data.checks} summary={data.summary} onRevealTick={onRevealTick} />;
    if (type === "capability") return <CapabilityReportCard data={data} onRevealTick={onRevealTick} />;
    if (type === "tools") return <ToolsReportCard data={data} onRevealTick={onRevealTick} />;
    if (type === "skills") return <SkillsReportCard data={data} onRevealTick={onRevealTick} />;
    if (type === "clarification_required" || type === "clarification") return <ClarificationCard data={data} onAnswer={onAnswer} onRevealTick={onRevealTick} />;
    return null;
  })();
  return <ReportErrorBoundary>{content}</ReportErrorBoundary>;
}

/* ---------- Start screen ---------- */

function StartScreen({ onSuggestion }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 18 }}>
      <div style={{ textAlign: "center" }}>
        <div style={{ fontFamily: SANS, fontSize: 22, fontWeight: 700, color: COLORS.text, letterSpacing: 0.3 }}>AURA</div>
        <div style={{ fontFamily: MONO, fontSize: 11, color: COLORS.textFaint, letterSpacing: 1, marginTop: 3 }}>Adaptive Unified Reasoning Agent</div>
        <div style={{ fontFamily: SANS, fontSize: 14, color: COLORS.textDim, marginTop: 14 }}>How can I help?</div>
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, justifyContent: "center", maxWidth: 520 }}>
        {SUGGESTIONS.map((s) => (
          <button
            key={s.label}
            onClick={() => onSuggestion(s.label)}
            style={{
              fontFamily: SANS, fontSize: 12.5, padding: "8px 14px", borderRadius: 999,
              border: `1px solid ${COLORS.border}`, background: COLORS.panel, color: COLORS.text,
              cursor: "pointer", display: "flex", alignItems: "center", gap: 7,
            }}
            onMouseEnter={(e) => (e.currentTarget.style.borderColor = COLORS.neonDim)}
            onMouseLeave={(e) => (e.currentTarget.style.borderColor = COLORS.border)}
          >
            <span>{s.icon}</span>{s.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/* ---------- Command input ---------- */

/* ---------- Voice recorder ----------
   Real browser microphone capture via MediaRecorder + a live AnalyserNode
   waveform — no fake looping animation, no fabricated timer. This replaces
   the old "toggle a boolean, turn things green" mic button. State machine:

     idle -> recording -> recorded -> sending -> idle
                 |            |
                 v            v
               idle         idle          (cancel/discard, any point)
                 \____________\__________> error -> idle (auto, w/ toast-free
                                                       inline message)

   The recorded clip is only ever transcribed (POST /voice/transcribe) and
   handed to the exact same onSend(text) path typed messages use — this
   component never talks to the chat/orchestrator itself, so there is
   nothing here that can diverge from normal text chat behavior. */

const VOICE_IDLE = "idle";
const VOICE_RECORDING = "recording";
const VOICE_RECORDED = "recorded";
const VOICE_SENDING = "sending";
const VOICE_ERROR = "error";

function pickAudioMimeType() {
  const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/mpeg"];
  if (typeof MediaRecorder === "undefined") return "";
  for (const c of candidates) {
    if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(c)) return c;
  }
  return "";
}

function extFromMime(mime) {
  if (!mime) return "webm";
  if (mime.includes("webm")) return "webm";
  if (mime.includes("mp4")) return "m4a";
  if (mime.includes("mpeg")) return "mp3";
  if (mime.includes("wav")) return "wav";
  return "dat";
}

// Maps /voice/transcribe's machine-readable `error` codes to short,
// differentiated HUD copy. The full reason always goes to the server log
// version the person actually sees.
const VOICE_ERROR_COPY = {
  empty_audio: "That recording was empty.",
  stt_unavailable: "Speech-to-text isn't available right now.",
  empty_transcript: "Didn't catch any speech in that recording.",
  decode_or_transcribe_failed: "Couldn't process that recording.",
  stt_busy: "Still transcribing your last recording — try again in a moment.",
};

function VoiceRecorderBar({ voiceState, elapsedSec, errorMsg, canvasRef, onCancel, onStop, onSend }) {
  const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
  const ss = String(elapsedSec % 60).padStart(2, "0");
  const recording = voiceState === VOICE_RECORDING;
  const recorded = voiceState === VOICE_RECORDED;
  const sending = voiceState === VOICE_SENDING;
  const isError = voiceState === VOICE_ERROR;

  return (
    <div style={{
      display: "flex", alignItems: "center", gap: 10,
      background: COLORS.panelGlass, backdropFilter: "blur(14px)",
      border: `1px solid ${isError ? COLORS.danger + "88" : COLORS.borderGlass}`, borderRadius: 26,
      padding: "8px 10px 8px 8px", minHeight: 48, boxSizing: "border-box",
      boxShadow: "0 8px 30px rgba(0,0,0,0.35)",
    }}>
      <button
        onClick={onCancel}
        title="Discard recording"
        aria-label="Discard recording"
        disabled={sending}
        className="aura-hover"
        style={{
          width: 30, height: 30, borderRadius: "50%", flexShrink: 0, border: `1px solid ${COLORS.borderGlass}`,
          background: "transparent", color: COLORS.textDim, cursor: sending ? "default" : "pointer",
          display: "flex", alignItems: "center", justifyContent: "center", fontSize: 13, opacity: sending ? 0.4 : 1,
        }}
      >🗑</button>

      {isError ? (
        <div style={{ flex: 1, fontFamily: MONO, fontSize: 11.5, color: COLORS.danger, padding: "0 4px" }}>
          {errorMsg || "Microphone error."}
        </div>
      ) : (
        <>
          <span style={{
            fontFamily: MONO, fontSize: 11.5, color: recording ? COLORS.neon : COLORS.textDim,
            minWidth: 46, display: "flex", alignItems: "center", gap: 5, flexShrink: 0,
          }}>
            {recording && (
              <span style={{
                width: 7, height: 7, borderRadius: "50%", background: COLORS.neon,
                boxShadow: `0 0 8px ${COLORS.neon}`, animation: "aura-rec-pulse 1.1s ease-in-out infinite",
              }} />
            )}
            {mm}:{ss}
          </span>

          <canvas
            ref={canvasRef}
            width={320}
            height={32}
            aria-hidden="true"
            style={{ flex: 1, height: 32, display: "block", minWidth: 0 }}
          />

          {sending && (
            <span style={{ fontFamily: MONO, fontSize: 10, color: COLORS.textFaint, flexShrink: 0 }}>Transcribing…</span>
          )}
        </>
      )}

      {recording ? (
        <button
          onClick={onStop}
          title="Stop recording"
          aria-label="Stop recording"
          className="aura-hover"
          style={{
            width: 32, height: 32, borderRadius: "50%", flexShrink: 0, border: `1px solid ${COLORS.neonDim}`,
            background: COLORS.neonFaint, color: COLORS.neon, cursor: "pointer",
            display: "flex", alignItems: "center", justifyContent: "center", fontSize: 12,
          }}
        >■</button>
      ) : (
        <button
          onClick={onSend}
          title="Send recording"
          aria-label="Send recording"
          disabled={!recorded || sending}
          style={{
            width: 32, height: 32, borderRadius: "50%", flexShrink: 0, border: "none",
            display: "flex", alignItems: "center", justifyContent: "center",
            background: (!recorded || sending) ? "#474a46" : "#FFFFFF",
            color: "#05070D", cursor: (!recorded || sending) ? "default" : "pointer",
            transition: "background .15s ease",
          }}
        >
          {sending ? (
            <span style={{
              width: 12, height: 12, borderRadius: "50%",
              border: "2px solid #05070D55", borderTopColor: "#05070D",
              animation: "aura-spin .7s linear infinite", display: "inline-block",
            }} />
          ) : <ArrowUp size={18} strokeWidth={3} />}
        </button>
      )}
    </div>
  );
}

const CommandInput = forwardRef(function CommandInput({ onSend, sending, attachment, onAttach, onRemoveAttachment, onVoiceState }, ref) {
  const [input, setInput] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const fileRef = useRef(null);
  const textareaRef = useRef(null);

  // ---- voice recorder state ----
  const [voiceState, setVoiceState] = useState(VOICE_IDLE);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [recordedBlob, setRecordedBlob] = useState(null); // { blob, mimeType }
  const [voiceError, setVoiceError] = useState("");
  const canvasRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const streamRef = useRef(null);
  const audioCtxRef = useRef(null);
  const analyserRef = useRef(null);
  const rafRef = useRef(null);
  const timerRef = useRef(null);
  const chunksRef = useRef([]);
  const errorTimeoutRef = useRef(null);
  const autoSendRef = useRef(false); // set true by stopAndSend() so onstop skips the manual confirm tap

  const setVoice = useCallback((s) => { setVoiceState(s); onVoiceState?.(s); }, [onVoiceState]);

  const clearCanvas = useCallback(() => {
    const canvas = canvasRef.current;
    if (canvas) canvas.getContext("2d")?.clearRect(0, 0, canvas.width, canvas.height);
  }, []);

  const drawWaveform = useCallback(() => {
    const canvas = canvasRef.current;
    const analyser = analyserRef.current;
    if (!canvas || !analyser) return;

    // Backing-store size must track the canvas's actual rendered box (it's
    // flex:1, not a fixed 320px) and devicePixelRatio, or the waveform draws
    // into a buffer that's the wrong size for what's on screen — on some
    // browsers that reads as "nothing visible" rather than "blurry".
    const dpr = window.devicePixelRatio || 1;
    const cssW = canvas.clientWidth || 320;
    const cssH = canvas.clientHeight || 32;
    const targetW = Math.max(1, Math.round(cssW * dpr));
    const targetH = Math.max(1, Math.round(cssH * dpr));
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); // draw in CSS-pixel units regardless of backing-store size
    const bufferLength = analyser.fftSize;
    const dataArray = new Uint8Array(bufferLength);
    let loggedFirstFrame = false;

    const render = () => {
      if (!analyserRef.current) return; // stopped — freeze whatever is currently painted
      rafRef.current = requestAnimationFrame(render);
      analyserRef.current.getByteTimeDomainData(dataArray);

      if (!loggedFirstFrame) {
        // One-time, not per-frame — confirms the analyser is actually
        // receiving mic data the first time this loop runs.
        loggedFirstFrame = true;
        console.debug("[AURA voice] waveform loop started", {
          audioCtxState: audioCtxRef.current?.state,
          canvasCssSize: [cssW, cssH],
          canvasBufferSize: [canvas.width, canvas.height],
          sampleBin: dataArray[0],
        });
      }

      const w = cssW, h = cssH;
      ctx.clearRect(0, 0, w, h);
      const barCount = 40;
      const step = Math.max(1, Math.floor(bufferLength / barCount));
      const barW = w / barCount;
      ctx.fillStyle = COLORS.neon;
      for (let i = 0; i < barCount; i++) {
        const v = dataArray[i * step] / 128 - 1; // -1..1
        const amp = Math.max(0.06, Math.min(1, Math.abs(v) * 2.4));
        const barH = amp * h;
        ctx.globalAlpha = 0.5 + amp * 0.5;
        ctx.fillRect(i * barW + 1, (h - barH) / 2, Math.max(1.5, barW - 2), barH);
      }
      ctx.globalAlpha = 1;
    };
    render();
  }, []);

  // The canvas only exists in the DOM once VoiceRecorderBar renders (i.e.
  // once voiceState leaves "idle"). Calling drawWaveform() synchronously
  // inside startRecording() ran before that render committed, so
  // canvasRef.current was still null and the loop silently no-op'd. Driving
  // it from an effect on voiceState guarantees the canvas is mounted first.
  useEffect(() => {
    if (voiceState === VOICE_RECORDING) {
      drawWaveform();
    }
  }, [voiceState, drawWaveform]);

  const releaseMedia = useCallback(() => {
    if (timerRef.current) { clearInterval(timerRef.current); timerRef.current = null; }
    if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = null; }
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    if (audioCtxRef.current) { audioCtxRef.current.close().catch(() => {}); audioCtxRef.current = null; }
    analyserRef.current = null;
  }, []);

  const showError = useCallback((msg) => {
    releaseMedia();
    mediaRecorderRef.current = null;
    chunksRef.current = [];
    setRecordedBlob(null);
    setVoiceError(msg);
    setVoice(VOICE_ERROR);
    if (errorTimeoutRef.current) clearTimeout(errorTimeoutRef.current);
    errorTimeoutRef.current = setTimeout(() => {
      setVoiceError("");
      setElapsedSec(0);
      clearCanvas();
      setVoice(VOICE_IDLE);
    }, 2600);
  }, [releaseMedia, setVoice, clearCanvas]);

  const startRecording = useCallback(async () => {
    if (voiceState !== VOICE_IDLE) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      showError("Microphone isn't available in this browser.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const audioCtx = new AudioCtx();
      audioCtxRef.current = audioCtx;
      if (audioCtx.state === "suspended") {
        // Some browsers create AudioContext suspended even inside a user
        // gesture handler (autoplay policy quirks) — without this, the
        // analyser silently never receives data and the waveform stays flat.
        try { await audioCtx.resume(); } catch { /* best effort */ }
      }
      const source = audioCtx.createMediaStreamSource(stream);
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.75;
      source.connect(analyser);
      analyserRef.current = analyser;

      const mimeType = pickAudioMimeType();
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      chunksRef.current = [];
      recorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) chunksRef.current.push(e.data); };
      recorder.onstop = () => {
        const type = recorder.mimeType || mimeType || "audio/webm";
        const blob = new Blob(chunksRef.current, { type });
        chunksRef.current = [];
        const blobObj = { blob, mimeType: type };
        setRecordedBlob(blobObj);
        // Auto-send while recording requests immediate send (no
        // manual confirm tap) — recordedBlob's state update isn't visible
        // synchronously here, so hand the blob straight to transcribeAndSend
        // instead of waiting a render cycle for sendRecording() to see it.
        if (autoSendRef.current) {
          autoSendRef.current = false;
          transcribeAndSend(blobObj);
        }
      };
      recorder.onerror = () => showError("Recording failed unexpectedly.");
      mediaRecorderRef.current = recorder;
      recorder.start(100); // small timeslice so ondataavailable fires progressively

      setElapsedSec(0);
      timerRef.current = setInterval(() => setElapsedSec((s) => s + 1), 1000);
      setVoice(VOICE_RECORDING);
      // Waveform loop is started by the voiceState effect above, once the
      // canvas has actually mounted — not here.
    } catch (err) {
      const denied = err?.name === "NotAllowedError" || err?.name === "PermissionDeniedError";
      showError(denied ? "Microphone permission denied." : "Couldn't access the microphone.");
    }
  }, [voiceState, showError, setVoice]);

  const stopRecording = useCallback(() => {
    if (voiceState !== VOICE_RECORDING) return;
    if (timerRef.current) { clearInterval(timerRef.current); timerRef.current = null; }
    if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = null; }
    try { mediaRecorderRef.current?.stop(); } catch { /* already stopped */ }
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    if (audioCtxRef.current) { audioCtxRef.current.close().catch(() => {}); audioCtxRef.current = null; }
    analyserRef.current = null; // freezes the last painted waveform frame
    setVoice(VOICE_RECORDED);
  }, [voiceState, setVoice]);

  const cancelRecording = useCallback(() => {
    releaseMedia();
    try { mediaRecorderRef.current?.stop(); } catch { /* already stopped */ }
    mediaRecorderRef.current = null;
    chunksRef.current = [];
    setRecordedBlob(null);
    setElapsedSec(0);
    setVoiceError("");
    clearCanvas();
    setVoice(VOICE_IDLE);
  }, [releaseMedia, clearCanvas, setVoice]);

  const transcribeAndSend = useCallback(async (blobObj) => {
    if (!blobObj) return;
    setVoice(VOICE_SENDING);
    try {
      const ext = extFromMime(blobObj.mimeType);
      console.debug("[AURA voice] sending recording", {
        mimeType: blobObj.mimeType, ext, bytes: blobObj.blob.size,
      });
      const fd = new FormData();
      fd.append("file", blobObj.blob, `recording.${ext}`);
      const resp = await fetch(`${API_BASE}/voice/transcribe`, { method: "POST", body: fd });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || !data.text) throw new Error(data.error || `http_${resp.status}`);

      setRecordedBlob(null);
      setElapsedSec(0);
      clearCanvas();
      setVoice(VOICE_IDLE);
      onSend(data.text); // same onSend(text) path typed messages and the manual mic button use
    } catch (err) {
      showError(VOICE_ERROR_COPY[err.message] || "Couldn't transcribe that recording.");
    }
  }, [setVoice, clearCanvas, onSend, showError]);

  const sendRecording = useCallback(() => {
    if (!recordedBlob || voiceState !== VOICE_RECORDED) return;
    transcribeAndSend(recordedBlob);
  }, [recordedBlob, voiceState, transcribeAndSend]);

  // Cleanup on unmount — never leave mic tracks / AudioContext open behind us.
  useEffect(() => {
    return () => {
      if (errorTimeoutRef.current) clearTimeout(errorTimeoutRef.current);
      if (timerRef.current) clearInterval(timerRef.current);
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
      try { mediaRecorderRef.current?.stop(); } catch { /* noop */ }
      streamRef.current?.getTracks().forEach((t) => t.stop());
      if (audioCtxRef.current) audioCtxRef.current.close().catch(() => {});
    };
  }, []);

  const filtered = SLASH_COMMANDS.filter((c) => c.cmd.startsWith(input.slice(1).toLowerCase()));

  useEffect(() => {
    setMenuOpen(input.startsWith("/") && filtered.length > 0 && input.length <= 12);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [input]);

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 240)}px`;
    }
  }, [input]);

  const submit = (text) => {
    const val = (text ?? input).trim();
    if (!val || sending) return;
    onSend(val);
    setInput("");
    setMenuOpen(false);
  };

  const pickCommand = (cmd) => { submit("/" + cmd); };

  const voiceActive = voiceState !== VOICE_IDLE;

  // Imperative handle used by the Claude panel's Continue action (setText).
  // startRecording/stopAndSend/cancelRecording remain available for the
  // manual voice controls in this component.
  useImperativeHandle(ref, () => ({
    startRecording,
    stopAndSend: () => {
      if (voiceState !== VOICE_RECORDING) return;
      autoSendRef.current = true;
      stopRecording();
    },
    cancelRecording: () => {
      if (voiceState !== VOICE_RECORDING) return;
      cancelRecording();
    },
    isRecording: () => voiceState === VOICE_RECORDING,
    setText: (t) => {
      setInput(t);
      setTimeout(() => textareaRef.current?.focus(), 0);
    },
    focus: () => textareaRef.current?.focus(),
  }), [startRecording, stopRecording, cancelRecording, voiceState]);

  return (
    <div   style={{position: "absolute", bottom: 0, left: 0, width: "100%", padding: "12px 22px 16px", boxSizing: "border-box"}}>
    
    
      {menuOpen && !voiceActive && (
        <div style={{
          position: "absolute", bottom: "100%", left: 22, right: 22, marginBottom: 6,
          background: COLORS.panelRaised, border: `1px solid ${COLORS.border}`, borderRadius: 8,
          overflow: "hidden", boxShadow: "0 8px 24px #00000088",
        }}>
          {filtered.map((c) => (
            <div key={c.cmd} onClick={() => pickCommand(c.cmd)}
              style={{ display: "flex", justifyContent: "space-between", padding: "8px 12px", cursor: "pointer", fontFamily: MONO, fontSize: 11.5 }}
              onMouseEnter={(e) => (e.currentTarget.style.background = COLORS.neonFaint)}
              onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
            >
              <span style={{ color: COLORS.neon }}>/{c.cmd}</span>
              <span style={{ color: COLORS.textFaint }}>{c.desc}</span>
            </div>
          ))}
        </div>
      )}

      {voiceActive ? (
        <VoiceRecorderBar
          voiceState={voiceState}
          elapsedSec={elapsedSec}
          errorMsg={voiceError}
          canvasRef={canvasRef}
          onCancel={cancelRecording}
          onStop={stopRecording}
          onSend={sendRecording}
        />
      ) : (
        <>
          {attachment && (
            <div style={{
              display: "inline-flex", alignItems: "center", gap: 6, marginBottom: 8,
              fontFamily: MONO, fontSize: 10.5, color: COLORS.textDim,
              border: `1px solid ${COLORS.border}`, borderRadius: 6, padding: "4px 9px",
            }}>
              📎 {attachment.name}
              <span onClick={onRemoveAttachment} style={{ cursor: "pointer", color: COLORS.textFaint }}>✕</span>
            </div>
          )}

          <div style={{
            display: "flex", alignItems: "flex-end", gap: 6,
            background: COLORS.panelGlass, backdropFilter: "blur(14px)",
            border: `1px solid ${COLORS.borderGlass}`, borderRadius: 26, padding: "8px 8px 8px 14px",
            boxShadow: "0 8px 30px rgba(0,0,0,0.35)",
          }}>
            <button
              onClick={() => fileRef.current?.click()}
              title="Attach a file"
              aria-label="Attach a file"
              className="aura-hover"
              style={{ width: 30, height: 30, borderRadius: "50%", border: `1px solid ${COLORS.borderGlass}`, background: "transparent", color: COLORS.textDim, cursor: "pointer", fontSize: 15, flexShrink: 0, display: "flex", alignItems: "center", justifyContent: "center" }}
            >+</button>
            <input ref={fileRef} type="file" style={{ display: "none" }}
              onChange={(e) => { if (e.target.files?.[0]) onAttach(e.target.files[0]); e.target.value = ""; }} />

            <textarea
              ref={textareaRef}
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                e.target.style.height = "auto";
                e.target.style.height = `${Math.min(e.target.scrollHeight, 240)}px`;
              }}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}
              placeholder="Write a message…  (try /memory)"
              rows={1}
              style={{
                flex: 1, resize: "none", background: "transparent", border: "none", outline: "none",
                color: COLORS.text, fontFamily: SANS, fontSize: 13.5, padding: "8px 4px", lineHeight: 1.5, minHeight: 24, maxHeight: 240, overflowY: "auto",
              }}
            />

            <button
              onClick={startRecording}
              title="Start voice recording"
              aria-label="Start voice recording"
              className="aura-mic-button"
              style={{
                width: 32, height: 32, borderRadius: "50%", flexShrink: 0,
                border: "1px solid transparent", background: "transparent",
                color: COLORS.textDim, cursor: "pointer",
                display: "flex", alignItems: "center", justifyContent: "center",
              }}
            ><Mic className="aura-mic-icon" /></button>

            <button
              onClick={() => submit()}
              disabled={sending || !input.trim()}
              title="Send"
              aria-label="Send message"
              style={{
                width: 32, height: 32, borderRadius: "50%", flexShrink: 0, border: "none",
                display: "flex", alignItems: "center", justifyContent: "center",
                background: sending ? COLORS.textFaint : input.trim() ? "#FFFFFF" : "#474a46",
                color: "#05070D", cursor: sending || !input.trim() ? "default" : "pointer",
                transition: "background .15s ease", fontSize: 22, fontFamily: "Segoe UI Symbol", fontWeight: 900,
              }}
            >
              {sending ? (
                <span style={{
                  width: 12, height: 12, borderRadius: "50%",
                  border: "2px solid #05070D55", borderTopColor: "#05070D",
                  animation: "aura-spin .7s linear infinite", display: "inline-block",
                }} />
              ) : <ArrowUp size={22} strokeWidth={3} />}
            </button>
          </div>
        </>
      )}
      <style>{`
        @keyframes aura-spin { to { transform: rotate(360deg); } }
        @keyframes aura-rec-pulse { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: .35; transform: scale(0.75); } }
      `}</style>
    </div>
  );
});

/* ============================================================
   Root
   ============================================================ */

export default function AuraHUD({ onSwap }) {
  const [booted, setBooted] = useState(false);
  // BootSequence is always mounted — never conditionally torn down. Unmounting
  // it the instant boot finished (the old `{!booted && <BootSequence/>}`
  // pattern) was itself a source of the reported flashing: a discrete
  // unmount + a separately-timed opacity transition on the HUD below it left
  // a gap where neither was reliably on screen. Now it just fades itself out
  // and stops intercepting pointer events — the HUD crossfades in underneath
  // instead of waiting for it to fully disappear first.
  return (
    <ToastProvider>
      <BootSequence done={booted} onDone={() => setBooted(true)} />
      <div style={{ opacity: booted ? 1 : 0, transition: "opacity .6s ease .1s", pointerEvents: booted ? "auto" : "none" }}>
        <AuraHUDInner onSwap={onSwap} />
      </div>
    </ToastProvider>
  );
}

const BOOT_LINES = [
  "Initializing Neural Core…",
  "Loading Memory Vault…",
  "Connecting Intelligence Layer…",
  "Synchronizing System…",
  "AURA Ready.",
];

/* ---------- Cinematic boot sequence ----------
   Loading → Welcome text → core materializes out of the text → core hands
   off to its docked position as the dashboard fades in. Runs once per app
   load; "SKIP" is there for anyone iterating on the UI who doesn't want to
   sit through it every refresh. No GSAP dependency — CSS keyframes + a
   staggered letter-reveal get the same "coming alive" feel without adding
   a package this environment can't resolve. */

/* Simple, dependency-free glowing orb for the boot cinematic. Deliberately
   not the real WebGL core — spinning up a second Three.js context just for
   a two-phase, sub-second boot animation isn't worth the complexity, and
   this way boot has zero chance of failing because of anything happening
   in the 3D scene. */
function BootOrb({ size = 120 }) {
  return (
    <div style={{ width: size, height: size, position: "relative" }}>
      <div style={{
        position: "absolute", inset: 0, borderRadius: "50%",
        background: `radial-gradient(circle, rgba(78,161,255,0.9) 0%, rgba(0,229,255,0.35) 45%, transparent 75%)`,
        filter: "blur(2px)", animation: "aura-boot-orb-pulse 1.6s ease-in-out infinite",
      }} />
      <div style={{
        position: "absolute", inset: size * 0.18, borderRadius: "50%",
        border: "1px solid rgba(0,229,255,0.5)", animation: "aura-boot-orb-spin 6s linear infinite",
      }} />
      <style>{`
        @keyframes aura-boot-orb-pulse { 0%,100% { transform: scale(1); opacity: 0.85; } 50% { transform: scale(1.08); opacity: 1; } }
        @keyframes aura-boot-orb-spin { from { transform: rotate(0deg) scaleX(0.6); } to { transform: rotate(360deg) scaleX(0.6); } }
      `}</style>
    </div>
  );
}

function BootSequence({ done, onDone }) {
  const [phase, setPhase] = useState(0); // 0 loading, 1 welcome, 2 materialize, 3 handoff
  const [lineIdx, setLineIdx] = useState(0);
  const [progress, setProgress] = useState(0);
  const bootAudioRef = useRef(null);

  useEffect(() => {
    const lineIv = setInterval(() => setLineIdx((i) => Math.min(i + 1, BOOT_LINES.length - 1)), 430);
    const progIv = setInterval(() => setProgress((p) => Math.min(100, p + 100 / (2200 / 40))), 40);
    const t0 = setTimeout(() => setPhase(1), 2300);
    return () => { clearInterval(lineIv); clearInterval(progIv); clearTimeout(t0); };
  }, []);

  // AURA boot sound — kicks off with the loading sequence, single pass, and
  // tears down cleanly. new Audio() + a caught play() lets Electron autoplay
  // naturally while a browser that blocks autoplay just fails silently.
  useEffect(() => {
    const audio = new Audio(bootSound);
    audio.volume = 0.5;      // ~50%, in the 40–60% HUD sweet spot
    audio.loop = false;      // one boot pass, no looping
    bootAudioRef.current = audio;
    const playPromise = audio.play();
    if (playPromise !== undefined) playPromise.catch(() => {});
    return () => {
      audio.pause();
      audio.currentTime = 0;
      bootAudioRef.current = null;
    };
  }, []);

  // Cut the sound the instant the HUD starts its handoff crossfade.
  useEffect(() => {
    if (done && bootAudioRef.current) {
      bootAudioRef.current.pause();
      bootAudioRef.current.currentTime = 0;
    }
  }, [done]);

  useEffect(() => {
    if (phase === 1) { const t = setTimeout(() => setPhase(2), 1900); return () => clearTimeout(t); }
    if (phase === 2) { const t = setTimeout(() => setPhase(3), 1100); return () => clearTimeout(t); }
    // Fire onDone the moment the handoff animation starts, not after it
    // finishes — the HUD then crossfades in underneath while this overlay
    // fades out, instead of leaving a gap where neither is visible.
    if (phase === 3) { onDone(); }
  }, [phase, onDone]);

  const particles = useMemo(() => Array.from({ length: 26 }, (_, i) => ({
    angle: (i / 26) * 360 + Math.random() * 10,
    dist: 70 + Math.random() * 60,
    delay: Math.random() * 0.15,
  })), []);

  return (
    <div style={{
      position: "fixed", inset: 0, zIndex: 200, background: COLORS.bgDeep,
      display: "flex", alignItems: "center", justifyContent: "center", flexDirection: "column",
      fontFamily: SANS, overflow: "hidden",
      opacity: done ? 0 : 1, transition: "opacity .5s ease", pointerEvents: done ? "none" : "auto",
    }}>
      <button
        onClick={onDone}
        style={{ position: "absolute", top: 18, right: 22, background: "transparent", border: "none", color: COLORS.textFaint, fontFamily: MONO, fontSize: 10, letterSpacing: 1, cursor: "pointer" }}
      >SKIP →</button>

      {phase === 0 && (
        <div style={{ textAlign: "center" }}>
          <div style={{ fontFamily: MONO, fontSize: 13, letterSpacing: 6, color: COLORS.blue, marginBottom: 22 }}>INITIALIZING AURA</div>
          <div style={{ fontFamily: MONO, fontSize: 12, color: COLORS.textDim, height: 20 }}>{BOOT_LINES[lineIdx]}</div>
          <div style={{ width: 220, height: 2, background: "#12181f", borderRadius: 2, marginTop: 22, overflow: "hidden" }}>
            <div style={{ width: `${progress}%`, height: "100%", background: `linear-gradient(90deg, ${COLORS.blue}, ${COLORS.secondary})`, transition: "width .1s linear" }} />
          </div>
        </div>
      )}

      {phase === 1 && (
        <div style={{ textAlign: "center" }}>
          <div style={{ fontSize: 26, fontWeight: 700, color: COLORS.text, letterSpacing: 0.4 }}>
            {"Welcome back.".split("").map((ch, i) => (
              <span key={i} style={{ display: "inline-block", opacity: 0, animation: `aura-letter-in .5s ease forwards ${i * 0.025}s` }}>
                {ch === " " ? "\u00A0" : ch}
              </span>
            ))}
          </div>
          <div style={{ fontFamily: MONO, fontSize: 12, color: COLORS.textFaint, marginTop: 14, opacity: 0, animation: "aura-boot-fade-in .8s ease .9s forwards" }}>
            Your systems are ready.
          </div>
        </div>
      )}

      {phase === 2 && (
        <div style={{ position: "relative", width: 220, height: 220, display: "flex", alignItems: "center", justifyContent: "center" }}>
          {particles.map((p, i) => {
            const rad = (p.angle * Math.PI) / 180;
            const x = Math.cos(rad) * p.dist, y = Math.sin(rad) * p.dist;
            return (
              <span key={i} style={{
                position: "absolute", width: 3, height: 3, borderRadius: "50%", background: COLORS.secondary,
                left: "50%", top: "50%", "--tx": `${x}px`, "--ty": `${y}px`,
                animation: `aura-particle-gather .9s ease ${p.delay}s forwards`,
              }} />
            );
          })}
          <div style={{ animation: "aura-core-materialize 1s ease forwards" }}>
            <BootOrb size={140} />
          </div>
        </div>
      )}

      {phase === 3 && (
        <div style={{ animation: "aura-boot-handoff .7s ease forwards" }}>
          <BootOrb size={90} />
        </div>
      )}

      <style>{`
        @keyframes aura-boot-fade-in { from { opacity:0; transform:translateY(6px);} to { opacity:1; transform:translateY(0);} }
        @keyframes aura-letter-in { from { opacity:0; transform: translateY(10px) scale(0.92); } to { opacity:1; transform:translateY(0) scale(1); } }
        @keyframes aura-particle-gather { from { transform: translate(var(--tx), var(--ty)) scale(1); opacity:1;} to { transform: translate(0,0) scale(0.2); opacity:0; } }
        @keyframes aura-core-materialize { from { opacity:0; transform: scale(0.3);} to { opacity:1; transform: scale(1);} }
        @keyframes aura-boot-handoff { from { opacity:1; transform: scale(1) translateY(0);} to { opacity:0; transform: scale(0.35) translateY(-160px);} }
      `}</style>
    </div>
  );
}

function AuraHUDInner({ onSwap }) {
  const [audioEnabled, setAudioEnabled] = useState(loadAudioPref); // browser TTS playback of AURA speech — persists across sessions
  const toast = useToast();
  const [connected, setConnected] = useState(false);
  // Stable connection state for UI - only transitions after confirmed changes
  const [stableConnected, setStableConnected] = useState(false);
  const connectionStabilityRef = useRef({
    consecutiveDisconnects: 0,
    consecutiveConnects: 0,
    lastStableState: false,
  });

  // ---- apiOnline: "is AURA itself reachable" ----
  // AUDIT FIX (2026-08-29, root cause 1): stableConnected above answers
  // ONLY "is this tab's /ws socket open" — a transport-layer signal, not
  // "is AURA alive." A successful /chat round trip (proof the backend,
  // orchestrator, and model path are all functioning) never used to feed
  // back into any online/offline indicator at all, so the HUD could show
  // "Core: Offline" while actively answering messages. apiOnline is the
  // TopBar's actual "Core" signal now — set true by ANY successful /chat
  // or health-check fetch, set false only after 2 consecutive health-poll
  // failures (never by a /ws hiccup alone).
  const [apiOnline, setApiOnline] = useState(false);
  const apiFailureCountRef = useRef(0);
  const markApiOnline = useCallback(() => {
    apiFailureCountRef.current = 0;
    setApiOnline((prev) => (prev ? prev : true));
  }, []);
  const markApiFailure = useCallback(() => {
    apiFailureCountRef.current += 1;
    if (apiFailureCountRef.current >= 2) setApiOnline(false);
  }, []);
  const [metrics, setMetrics] = useState({
    gpu: { name: "RTX 3060", util_pct: 34 }, vram_used_mb: 5222, vram_total_mb: 12288,
    ram_used_mb: 0, ram_total_mb: 0, ram_pct: 49, cpu_pct: 26, tokensPerSec: 40, model_name: "Qwen3.5 9B",
  });
  const [modelRoute, setModelRoute] = useState("dense"); // dense | moe | hybrid -> header MODE
  const [coreState, setCoreState] = useState("idle");
  const [activeSatellites, setActiveSatellites] = useState(new Set());
  const [latency, setLatency] = useState(51);
  const [debugMode, setDebugMode] = useState(false);
  const [debugFlags, setDebugFlags] = useState({ force_moe: false, disable_tools: false, disable_rag: false });

  const [sending, setSending] = useState(false);
  const [attachment, setAttachment] = useState(null);
  const [messages, setMessages] = useState([]);

  // ---- AURA Core Focus Mode ----
  // Focus Mode is exploration-only: the orbital system moves forward so the
  // user can look around and pick a capability. It is never the place a
  // report is displayed — selecting an orb hands off to the chat (see
  // runFocusReport below) and the core returns to its HUD position.
  // selectedOrbId: which capability orb (if any) is currently highlighted.
  const [focusMode, setFocusMode] = useState(false);
  const [selectedOrbId, setSelectedOrbId] = useState(null);

  // ---- AURA Core auto-hide (top bar + core hover) ----
  const [coreAutoVisible, setCoreAutoVisible] = useState(true);
  const hideTimerRef = useRef(null);
  const cancelHideTimer = useCallback(() => { if (hideTimerRef.current) { clearTimeout(hideTimerRef.current); hideTimerRef.current = null; } }, []);
  const scheduleHide = useCallback(() => { cancelHideTimer(); if (focusMode) return; hideTimerRef.current = setTimeout(() => setCoreAutoVisible(false), CORE_AUTO_HIDE_DELAY_MS); }, [cancelHideTimer, focusMode]);
  const showCore = useCallback(() => { cancelHideTimer(); setCoreAutoVisible(true); }, [cancelHideTimer]);
  useEffect(() => { scheduleHide(); return () => cancelHideTimer(); }, [scheduleHide, cancelHideTimer]);
  useEffect(() => { if (focusMode) showCore(); else scheduleHide(); }, [focusMode, showCore, scheduleHide]);

  const [memoryStats, setMemoryStats] = useState({ indexed: 0, memories: 0, vectors: 0, lastSync: "" });
  const [memoryEntries, setMemoryEntries] = useState([]);

  // CLAUDE — persistent session history (single source of truth = backend registry .aura/claude_sessions.json via GET /claude/sessions + claude.* WS events)
  const [claudeSessions, setClaudeSessions] = useState({}); // session_id -> record
  const [expandedTaskId, setExpandedTaskId] = useState(null); // single-selection UI state only
  const claudeElapsedRef = useRef(null);
  const mergeClaudeSessions = useCallback((records) => {
    if (!records || !records.length) return;
    setClaudeSessions((prev) => {
      const next = { ...prev };
      for (const r of records) {
        const id = r.session_id || r.id;
        if (!id) continue;
        const existing = next[id];
        next[id] = existing ? { ...existing, ...r } : r;
      }
      return next;
    });
  }, []);
  // Authoritative replace from GET /claude/sessions — removes orphan placeholders after rekey
  const replaceClaudeSessions = useCallback((records) => {
    const next = {};
    for (const r of records || []) {
      const id = r.session_id || r.id;
      if (!id) continue;
      next[id] = r;
    }
    setClaudeSessions(next);
  }, []);
  const upsertClaudeSession = useCallback((patch) => {
    const id = patch.session_id || patch.id;
    if (!id) return;
    setClaudeSessions((prev) => ({ ...prev, [id]: { ...(prev[id]||{}), ...patch } }));
  }, []);
  // Initial + reconnect fetch of authoritative history (authoritative replace, idempotent)
  const fetchClaudeSessions = useCallback(async () => {
    try {
      const r = await fetch(`${API_BASE}/claude/sessions`);
      if (!r.ok) return;
      const data = await r.json();
      if (Array.isArray(data.sessions)) replaceClaudeSessions(data.sessions);
    } catch {}
  }, [replaceClaudeSessions]);
  useEffect(() => { fetchClaudeSessions(); }, [fetchClaudeSessions]);
  // Ref for WS handler to call fetch on reconnect
  const fetchClaudeSessionsRef = useRef(fetchClaudeSessions);
  useEffect(() => { fetchClaudeSessionsRef.current = fetchClaudeSessions; }, [fetchClaudeSessions]);
  const handleClaudeContinue = useCallback((rec) => {
    const title = rec.title || rec.name || "this task";
    const msg = continuationMessage(title, (rec.status||"").toLowerCase());
    commandInputRef.current?.setText(msg);
  }, []);

  // Health is probed from real endpoints below (see the health-check effect) —
  // never hardcoded to "connected". These defaults are the honest starting
  // point (unknown = not ok) until the first check resolves.
  const [healthChecks, setHealthChecks] = useState([
    { label: "Ollama", ok: false },
    { label: "FAISS", ok: false },
    { label: "FastAPI", ok: false },
    { label: "Orchestrator", ok: false },
  ]);
  // Track consecutive failures/successes for stable state transitions
  const healthStabilityRef = useRef({
    consecutiveFailures: 0,
    consecutiveSuccesses: 0,
    lastStableState: null, // true = online, false = offline, null = unknown
  });

  // Tools/Skills capability data — sourced entirely from GET /system/capabilities
  // (see the polling effect below). Nothing here is hardcoded; an empty
  // registry renders as "0 Registered" / "0 Loaded", not a fake count.
  const [capData, setCapData] = useState({
    automation: { orb: "red", status: "Idle" },
    tools: { count: 0, registered: 0, items: [] },
    skills: { count: 0, loaded: 0, items: [] },
  });
  // loading -> first fetch hasn't resolved yet; ready -> last fetch succeeded;
  // error -> backend unreachable, panel shows "AURA Core Offline".
  const [capStatus, setCapStatus] = useState("loading");

  const wsRef = useRef(null);
  const helloSentRef = useRef(false);
  // AUDIT FIX (2026-08-29, root causes 1b & 5): every socket "generation"
  // gets a number. A socket's onopen/onclose/onmessage callbacks capture
  // the generation that was current when THAT socket was created, and
  // check it against wsGenerationRef.current before writing any state. If
  // a newer generation has already started (effect re-ran, or a fresh
  // connect() replaced this socket), a stale socket's callbacks become
  // no-ops instead of being able to overwrite a healthier, newer
  // connection's state — this is the "connection identity" mechanism
  // needed to stop a stale onclose from marking a live connection offline.
  const wsGenerationRef = useRef(0);
  // handleClaudeEvent is recreated whenever any of its own dependencies
  // change (its dependencies are session state) — which happens often.
  // It used to
  // be a direct dependency of the /ws effect below, which meant the
  // socket was torn down and reconnected every time handleClaudeEvent's
  // identity changed — a self-inflicted reconnect loop, not a real
  // network event. Mirroring it into a ref lets the effect read the
  // latest handler without ever needing to depend on it.
  const handleClaudeEventRef = useRef(null);
  const tokenTimestamps = useRef([]);
  const chatEndRef = useRef(null);
  const commandInputRef = useRef(null); // imperative handle for the command input (e.g. Claude continue)
  // Track WebSocket reconnection state to avoid false "Not sent" toasts
  const wsReconnectingRef = useRef(false);

  const sendWs = useCallback((payload) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      console.log("[AURA-HUD] WS TX:", payload);
      ws.send(JSON.stringify(payload));
      // Clear reconnecting state on successful send
      wsReconnectingRef.current = false;
    } else {
      console.warn(
        `[AURA-HUD] WS TX dropped — socket not open (readyState=${ws ? ws.readyState : "no socket"}):`,
        payload
      );
      // Only show toast if we're not already in a reconnecting state
      // (avoids false "Not sent" during brief reconnection windows)
      if (!wsReconnectingRef.current) {
        wsReconnectingRef.current = true;
        toast({
          title: "Not sent",
          description: "Live connection to AURA is down — reconnecting…",
          variant: "error",
          duration: 3000,
        });
      }
    }
  }, [toast]);

  // Audio button is the master browser-TTS preference. It persists in
  // localStorage and gates speakOnPC() in runQuery below.
  const audioEnabledRef = useRef(audioEnabled);
  useEffect(() => { audioEnabledRef.current = audioEnabled; }, [audioEnabled]);

  const toggleAudioEnabled = useCallback(() => {
    setAudioEnabled((prev) => {
      const next = !prev;
      saveAudioPref(next);
      if (!next) {
        // Cancel immediately AND record the flip time so an in-flight
        // speakOnPC() callback (utter.onend/onerror) from a response that
        // started speaking before this toggle.
        try { window.speechSynthesis?.cancel(); } catch { /* best effort */ }
      }
      return next;
    });
  }, []);

  // Reasoning / Memory / Search stay as simple session-level rows — Tools
  // and Skills are no longer part of this list; they're rendered directly
  // from capData (live /system/capabilities data) inside CapabilitiesPanel,
  const capabilities = useMemo(() => ([
    { key: "reasoning", icon: "🧠", label: "Reasoning", status: "Active", active: true },
    { key: "memory", icon: "📚", label: "Memory", status: "Connected", active: true },
    { key: "search", icon: "🔎", label: "Search", status: "Available", active: true },

  ]), []);

  // Real status for each orbiting capability module — every value here traces
  // back to an actual check (healthChecks, apiOnline) or a
  // documented implementation gap, never a hardcoded "online".
  // System orb uses authoritative apiOnline (GET /system/health + chat success) — not WS flapping.
  const capabilityStatus = useMemo(() => {
    const ollamaOk = healthChecks.find((c) => c.label === "Ollama")?.ok ?? false;
    const faissOk = healthChecks.find((c) => c.label === "FAISS")?.ok ?? false;
    const orchestratorOk = healthChecks.find((c) => c.label === "Orchestrator")?.ok ?? false;
    const backendOk = healthChecks.find((c) => c.label === "FastAPI")?.ok ?? apiOnline;
    const hasMic = typeof navigator !== "undefined" && !!navigator.mediaDevices;
    // Use apiOnline/backendOk as authoritative backend signal — stableConnected is WS transport only.
    const allHealthy = apiOnline && backendOk && ollamaOk && faissOk && orchestratorOk;
    const someHealthy = apiOnline && backendOk && (ollamaOk || faissOk || orchestratorOk);
    // Automation: derives from live work (Claude sessions)
    const automationWorkRunning = Object.values(claudeSessions).some((s) => {
      const st = (s.status||"").toLowerCase();
      return st === "working" || st === "starting" || st === "waiting";
    });
    const automationState = !backendOk ? "offline" : automationWorkRunning ? "online" : (Object.keys(claudeSessions).length ? "online" : "offline");
    return {
      memory: faissOk ? "online" : "offline",
      models: ollamaOk ? "online" : "offline",
      voice: hasMic ? "warning" : "offline",
      vision: "offline",
      agents: orchestratorOk ? "online" : "offline",
      automation: automationState,
      system: !backendOk || !apiOnline ? "offline" : allHealthy ? "online" : someHealthy ? "warning" : "warning",
    };
  }, [healthChecks, apiOnline, claudeSessions]);

  const addMessage = useCallback((msg) => {
    setMessages((m) => [...m, { id: uid(), ...msg }]);
  }, []);

  const withActivity = useCallback((steps, cb) => {
    const id = uid();
    setMessages((m) => [...m, { id, role: "assistant", kind: "text", text: "", activity: { steps: steps.slice(0, 1), status: "working" } }]);
    let i = 1;
    const iv = setInterval(() => {
      setMessages((m) => m.map((msg) => msg.id === id
        ? { ...msg, activity: { ...msg.activity, steps: steps.slice(0, i + 1) } }
        : msg));
      i++;
      if (i >= steps.length) {
        clearInterval(iv);
        setTimeout(() => {
          const result = cb();
          setMessages((m) => m.map((msg) => msg.id === id
            ? { ...result, id, role: "assistant", activity: { steps, status: "done", summary: steps[steps.length - 1] } }
            : msg));
          setCoreState("idle");
          setActiveSatellites(new Set());
        }, 260);
      }
    }, 260);
  }, []);

  /* ---- quick actions ---- */

  const runMemoryReport = useCallback(() => {
    setCoreState("searching_memory");
    setActiveSatellites(new Set(["memory"]));
    withActivity(["Querying vector index…", "Ranking recent memories…", "Compiling report"], () => {
      const total = memoryStats.memories;
      const recent = memoryEntries
        .slice()
        .sort((a, b) => b.ts - a.ts)
        .slice(0, 6)
        .map((e) => ({
          title: e.doc,
          date: (() => {
            const d = new Date(e.ts);
            const days = Math.floor((Date.now() - e.ts) / 86400000);
            if (days === 0) return "Today";
            if (days === 1) return "Yesterday";
            return d.toLocaleDateString();
          })(),
          snippet: e.snippet,
        }));
      return {
        kind: "report", reportType: "memory",
        reportData: {
          total, recent,
          summary: `Found ${total.toLocaleString()} indexed memories, most recently synced ${formatLastSync(memoryStats.lastSync)}.`,
        },
      };
    });
  }, [withActivity, memoryEntries, memoryStats.memories, memoryStats.lastSync]);

  const runHealthReport = useCallback(() => {
    setCoreState("executing");
    setActiveSatellites(new Set(["system", "models", "agents"]));
    const find = (label) => healthChecks.find((c) => c.label === label);
    const backendOk = find("FastAPI")?.ok ?? apiOnline;
    withActivity(["Checking model backend…", "Checking memory index…", "Checking orchestrator…", "Compiling report"], () => {
      const checks = [
        { label: "Models", ok: find("Ollama")?.ok ?? false, detail: find("Ollama")?.ok ? "Ollama Connected" : "Ollama Offline" },
        { label: "Memory", ok: find("FAISS")?.ok ?? false, detail: find("FAISS")?.ok ? "FAISS Online" : "FAISS unreachable" },
        { label: "Backend", ok: backendOk, detail: backendOk ? "FastAPI Running" : "Backend unreachable :8000" },
        { label: "Runtime", ok: find("Orchestrator")?.ok ?? false, detail: find("Orchestrator")?.ok ? "Orchestrator Online" : "Orchestrator unreachable" },
      ];
      const failing = checks.filter((c) => !c.ok).map((c) => c.label);
      const summary = failing.length === 0
        ? "System health is currently stable — every subsystem is reachable and responding."
        : `System health is degraded — ${failing.join(", ")} ${failing.length === 1 ? "is" : "are"} currently unreachable.`;
      return { kind: "report", reportType: "health", reportData: { checks, summary } };
    });
  }, [withActivity, healthChecks, apiOnline]);

  const runCapabilityDetail = useCallback((label, detail, status) => {
    setCoreState("thinking");
    withActivity([`Looking up ${label.toLowerCase()}…`], () => ({
      kind: "report", reportType: "capability",
      reportData: { label, status, detail },
    }));
  }, [withActivity]);

  function sidebarCapabilityDetail(key) {
    switch (key) {
      case "reasoning": return "Multi-step reasoning is active for this session. Complex queries route through the deliberate path automatically.";
      case "memory": return "Long-term memory is connected to the local vector index and available to every conversation.";
      case "search": return "Searches the live web for current information.";
      default: return "";
    }
  }

  // Tool/skill detail reports — built entirely from the live
  // /system/capabilities payload (capData), never hardcoded.
  const openToolDetail = useCallback((t) => {
    runCapabilityDetail(t.display_name || t.name, t.purpose || t.description || "", t.display_status || t.status);
  }, [runCapabilityDetail]);

  const openSkillDetail = useCallback((s) => {
    const toolsText = s.tools && s.tools.length ? `Tools: ${s.tools.join(", ")}.` : "No tools attached.";
    const purpose = s.purpose || s.description || "";
    runCapabilityDetail(s.name, `${purpose}${purpose ? " " : ""}${toolsText}`, s.display_status || s.status);
  }, [runCapabilityDetail]);

  const runToolsReport = useCallback(() => {
    setCoreState("thinking");
    withActivity(["Querying tool registry…", "Compiling report"], () => ({
      kind: "report", reportType: "tools",
      reportData: {
        registered: capData.tools.registered ?? capData.tools.count ?? 0,
        items: capData.tools.items,
      },
    }));
  }, [withActivity, capData]);

  const runSkillsReport = useCallback(() => {
    setCoreState("thinking");
    withActivity(["Querying skill registry…", "Compiling report"], () => ({
      kind: "report", reportType: "skills",
      reportData: {
        loaded: capData.skills.loaded ?? capData.skills.count ?? 0,
        items: capData.skills.items,
      },
    }));
  }, [withActivity, capData]);

  const handleSuggestion = useCallback((label) => {
    if (label === "Show latest memory") return runMemoryReport();
    if (label === "Run health check") return runHealthReport();
    runQuery(label);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runMemoryReport, runHealthReport]);

  const exitFocusMode = useCallback(() => {
    setFocusMode(false);
    setSelectedOrbId(null);
  }, []);

  // Clicking the core sphere itself toggles Focus Mode — enter to explore
  // the orbital system, exit to return to the HUD/chat.
  const handleCoreClick = useCallback(() => {
    setFocusMode((f) => {
      if (f) setSelectedOrbId(null);
      return !f;
    });
  }, []);

  // Clicking a capability orb: highlight it briefly (so the selection
  // reads), then hand off to the chat — the core shrinks back to its HUD
  // position, Focus Mode exits, and the matching report is posted as an
  // AURA message using the same word-by-word chat pipeline as the sidebar
  // and slash commands. Focus Mode itself never displays reports — it's
  // exploration-only; the chat is where AURA communicates.
  const runFocusReport = useCallback((id) => {
    setFocusMode(true);
    setSelectedOrbId(id);
    setActiveSatellites(new Set([id]));
    setCoreState(id === "memory" ? "searching_memory" : id === "system" ? "executing" : "thinking");

    setTimeout(() => {
      setFocusMode(false);
      setSelectedOrbId(null);
      if (id === "memory") runMemoryReport();
      else if (id === "system") runHealthReport();
      else if (id === "models") runCapabilityDetail("Models", `Ollama is ${capabilityStatus.models === "online" ? "connected and serving local inference." : "not reachable on localhost:11434."}`, capabilityStatus.models);
      else if (id === "agents") runCapabilityDetail("Orchestrator", connected ? "The Orchestrator is initialized and routing requests between Ollama and FAISS." : "Backend unreachable — Orchestrator status unknown.", capabilityStatus.agents);
      else if (id === "voice") runCapabilityDetail("Voice", "Microphone access is available in this browser, but the audio → speech-to-text pipeline isn't wired up on the backend yet.", capabilityStatus.voice);
      else if (id === "vision") runCapabilityDetail("Vision", "No vision pipeline exists in AURA yet — this module is a placeholder for future image/camera understanding.", capabilityStatus.vision);
      else if (id === "automation") runCapabilityDetail("Automation", "No standalone automation subsystem exists yet — scheduled/triggered tasks would live here.", capabilityStatus.automation);
    }, 550);
  }, [runMemoryReport, runHealthReport, runCapabilityDetail, capabilityStatus, connected]);

  // Clicking a capability module on the orbiting core opens the matching
  // report — always, whether the core is idle, mid-conversation, or being
  // dragged. There's exactly one core now, so there's no "which mode is it
  // in" branch that can silently swallow the click.
  const handleCapabilityClick = useCallback((id) => {
    runFocusReport(id);
  }, [runFocusReport]);

  const handleClaudeEvent = useCallback((data) => {
    console.log("[AURA-HUD] Claude event RX:", data);
    switch (data.type) {
      case "claude.task_result": {
        if (data.text) addMessage({ role: "assistant", kind: "text", text: data.text });
        const rid = data.session_id;
        if (rid) {
          upsertClaudeSession({ session_id: rid, status: data.ok ? "completed" : "failed", stage: data.stage || (data.ok ? "Completed" : "Failed"), last_action: data.last_action || (data.ok ? "Task completed" : `Error: ${data.text?.slice(0, 120)}`), result: data.ok ? data.text : undefined, error: data.ok ? null : data.text, files: data.files, files_changed: data.files_changed, duration_ms: data.duration_ms });
          // also refresh authoritative record (duration/files etc) without duplicating notification
          fetchClaudeSessionsRef.current?.();
        }
        break;
      }
      case "claude.task_started": {
        const sid = data.session_id;
        if (sid) {
          upsertClaudeSession({ session_id: sid, title: data.title || data.task || "Claude task", name: data.title || data.task || "Claude task", status: "working", stage: data.stage || "Starting", last_action: data.stage || "Starting", workspace: data.task_dir || "", created_at: new Date().toISOString(), updated_at: new Date().toISOString() });
        }
        break;
      }
      case "claude.task_rekey": {
        const oldId = data.old_id;
        const newId = data.new_id;
        if (oldId && newId) {
          setClaudeSessions((prev) => {
            const next = { ...prev };
            const oldRec = next[oldId];
            if (oldRec) {
              delete next[oldId];
              if (!next[newId]) next[newId] = { ...oldRec, session_id: newId, updated_at: new Date().toISOString() };
            }
            return next;
          });
          setExpandedTaskId((prev) => prev === oldId ? newId : prev);
        }
        break;
      }
      case "claude.task_progress": {
        const sid2 = data.session_id;
        if (sid2) upsertClaudeSession({ session_id: sid2, status:"working", stage: data.stage, last_action: data.last_action, updated_at: new Date().toISOString() });
        break;
      }
      default:
        break;
    }
  }, [upsertClaudeSession, addMessage]);

  // Keep the ref current on every render. This effect runs every time
  // handleClaudeEvent's identity changes, but — unlike before — it no longer
  // tears down or recreates the WebSocket to do so; it just updates a ref
  // the socket's own callbacks already read from.
  useEffect(() => {
    handleClaudeEventRef.current = handleClaudeEvent;
  }, [handleClaudeEvent]);

  /* ---- websocket: live agent_step events ---- */
  // AUDIT FIX (2026-08-29, root causes 1b & 5): this effect's dependency
  // array used to be [handleClaudeEvent]. Since handleClaudeEvent is recreated
  // on nearly every relevant state change, the socket was being closed
  // and reopened far more often than any real network event justified —
  // the direct mechanical cause of "Core: Offline" while AURA was
  // actively answering, and of the "Not sent" toast bursts. The
  // dependency array is now [] (connect once, for the life of the
  // component); the effect reads the always-current handler via
  // handleClaudeEventRef instead. Every callback below also checks
  // wsGenerationRef so a stale/superseded socket can never overwrite a
  // newer one's state.
  useEffect(() => {
    let retryTimer;

    function connect() {
      const myGeneration = ++wsGenerationRef.current;
      let ws;
      try { ws = new WebSocket(WS_URL); } catch {
        retryTimer = setTimeout(connect, 4000);
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        if (myGeneration !== wsGenerationRef.current) return; // superseded — ignore
        console.log("[HUD STATE] -> ONLINE (ws gen", myGeneration, ")");
        setConnected(true);
        wsReconnectingRef.current = false;
        const ref = connectionStabilityRef.current;
        ref.consecutiveConnects += 1;
        ref.consecutiveDisconnects = 0;
        if (ref.consecutiveConnects >= 2 && !ref.lastStableState) {
          ref.lastStableState = true;
          setStableConnected(true);
        }
        if (!helloSentRef.current) {
          ws.send(JSON.stringify({ type: "hud.hello", client: "aura_hud" }));
          helloSentRef.current = true;
        }
        // Reconcile Claude session history idempotently on every (re)connect — no duplicate entries
        fetchClaudeSessionsRef.current?.();
      };
      ws.onclose = () => {
        // THE core fix: a socket from an OLDER generation closing (e.g.
        // because this effect's cleanup ran and intentionally closed it
        // to make way for a fresh one) must never be allowed to mark the
        // CURRENT, possibly-already-healthy generation as disconnected.
        if (myGeneration !== wsGenerationRef.current) return;
        console.log("[HUD STATE] <- OFFLINE (ws gen", myGeneration, ")");
        setConnected(false);
        const ref = connectionStabilityRef.current;
        ref.consecutiveDisconnects += 1;
        ref.consecutiveConnects = 0;
        if (ref.consecutiveDisconnects >= 2 && ref.lastStableState) {
          ref.lastStableState = false;
          setStableConnected(false);
        }
        helloSentRef.current = false;
        retryTimer = setTimeout(connect, 4000);
      };
      ws.onerror = () => ws.close();
      ws.onmessage = (event) => {
        if (myGeneration !== wsGenerationRef.current) return;
        let data;
        try { data = JSON.parse(event.data); } catch { return; }

        // ---- claude.* namespaced events ----
        if (typeof data.type === "string" && data.type.startsWith("claude.")) {
          handleClaudeEventRef.current?.(data);
          return;
        }

        if (data.type !== "agent_step") return;

        if (data.step === "routing") setCoreState("thinking");
        if (data.step === "tool") {
          setCoreState("executing"); setActiveSatellites((s) => new Set(s).add("automation"));
          try {
            const inner = data.data?.data;
            const rtype = data.data?.response_type || inner?.type;
            if (rtype === "clarification_required" || inner?.type === "clarification_required") {
              setMessages((m) => [...m, { id: uid(), role: "assistant", kind: "report", reportType: "clarification_required", reportData: inner }]);
            }
          } catch {}
        }
        if (data.step === "model") { if (data.route) setModelRoute(data.route); setActiveSatellites((s) => new Set(s).add("models")); }
        if (data.step === "memory" && data.data?.chunks) { setCoreState("searching_memory"); setActiveSatellites((s) => new Set(s).add("memory")); }
        if (data.step === "token") {
          setCoreState("answering");
          tokenTimestamps.current.push(performance.now());
          tokenTimestamps.current = tokenTimestamps.current.filter((t) => performance.now() - t < 1000);
          setMetrics((m) => ({ ...m, tokensPerSec: tokenTimestamps.current.length || m.tokensPerSec }));
        }
         if (data.step === "reminder_due") {
          // Reminder is a browser notification, not a chat message — keep chat history clean
          const rems = data.data?.reminders || [];
          const list = rems.length ? rems : (data.data?.reminder_id ? [data.data] : []);
          for (const r of list) {
            const txt = r.text || data.message || "Reminder";
            const rid = r.id || r.reminder_id || txt;
            const dedupeKey = `aura:reminder:notified:${rid}`;
            try {
              const last = localStorage.getItem(dedupeKey);
              if (last && Date.now() - parseInt(last,10) < 60000) continue;
              localStorage.setItem(dedupeKey, String(Date.now()));
            } catch {}
            // Use existing Notification API with permission guard (no HUD toast, no chat)
            try {
              if (typeof Notification !== "undefined") {
                if (Notification.permission === "granted") {
                  new Notification("AURA Reminder", { body: txt });
                } else if (Notification.permission !== "denied") {
                  Notification.requestPermission().then(p => { if (p==="granted") new Notification("AURA Reminder", { body: txt }); });
                }
              }
            } catch {}
          }
        }
        if (data.step === "done") {
          setCoreState("idle"); setActiveSatellites(new Set());
          if (data.data?.elapsed_ms != null) setLatency(data.data.elapsed_ms);
        }
        if (data.step === "error") { setCoreState("idle"); setActiveSatellites(new Set()); }
      };
    }
    connect();

    return () => {
      // Invalidate this generation FIRST, so the impending close() below
      // fires onclose with myGeneration already stale — it will correctly
      // no-op instead of marking anything offline (mount/unmount, not a
      // real disconnect).
      wsGenerationRef.current++;
      clearTimeout(retryTimer);
      wsRef.current?.close();
      wsRef.current = null;
      helloSentRef.current = false;
    };
  }, []);

  /* ---- poll system metrics + indexed sources ---- */

  useEffect(() => {
    let cancelled = false;
    let first = true;
    let prevIndexed = 0;
    async function poll() {
      try {
        const statsResp = await fetch(`${API_BASE}/memory/stats`);
        const memListResp = await fetch(`${API_BASE}/memory/list`);
        const metricsResp = await fetch(`${API_BASE}/system/metrics`);
        const capResp = await fetch(`${API_BASE}/system/capabilities`);
        const stats = await statsResp.json();
        const memList = await memListResp.json();
        const m = await metricsResp.json();
        const cap = await capResp.json();
        if (!cancelled) {
          console.log("[AURA-HUD] /memory/stats response:", stats);
          console.log("[AURA-HUD] /memory/list response:", memList);
          console.log("[AURA-HUD] /system/capabilities response:", cap);
          setMetrics((prev) => ({ ...prev, ...m }));
          if (cap) {
            setCapData({
              automation: cap.automation ?? { orb: "red", status: "Idle" },
              tools: cap.tools ?? { count: 0, registered: 0, items: [] },
              skills: cap.skills ?? { count: 0, loaded: 0, items: [] },
            });
            setCapStatus("ready");
          }
          if (stats) {
            const nextIndexed = stats.indexed ?? 0;
            if (!first && nextIndexed !== prevIndexed) {
              toast({
                title: "Memory synchronized",
                description: `${nextIndexed} sources \u00b7 ${stats.memories} memories \u00b7 ${stats.vectors} vectors`,
                variant: "success",
              });
            }
            prevIndexed = nextIndexed;
            setMemoryStats({
              indexed: nextIndexed,
              memories: stats.memories ?? 0,
              vectors: stats.vectors ?? 0,
              lastSync: stats.lastSync ?? "",
            });
          }
          if (memList && Array.isArray(memList.memories)) {
            setMemoryEntries(memList.memories.map((mem) => ({
              doc: mem.doc,
              ts: mem.ts ? new Date(mem.ts).getTime() : Date.now(),
              snippet: mem.snippet || "",
            })));
          }
        }
      } catch (err) {
        console.error("[AURA-HUD] Memory poll failed:", err);
        if (!cancelled) {
          setCapStatus("error");
        }
      }
      first = false;
    }
    poll();
    const id = setInterval(poll, 10000);
    return () => { cancelled = true; clearInterval(id); };
  }, [toast]);

  /* ---- automatic memory sync: incremental scan every 15 minutes ---- */

  useEffect(() => {
    let cancelled = false;
    async function syncMemory() {
      try {
        const resp = await fetch(`${API_BASE}/memory/sync`, { method: "POST" });
        if (!resp.ok) return;
        const data = await resp.json();
        console.log("[AURA-HUD] Memory sync complete:", data);
        if (!cancelled && data.changed > 0) {
          toast({
            title: "Memory synchronized",
            description: `${data.sources} sources \u00b7 ${data.vectors} vectors`,
            variant: "success",
            duration: 2600,
          });
        }
      } catch (err) {
        if (!cancelled) console.error("[AURA-HUD] Memory sync failed:", err);
      }
    }

    const timer = setInterval(syncMemory, 15 * 60 * 1000);
    return () => clearInterval(timer);
  }, [toast]);

  // ---- real health checks — no fake/static states. Every indicator below
  // comes from an actual request, not an assumption. ----
  const checkOllama = useCallback(async () => {
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 2500);
      const r = await fetch("http://localhost:11434/api/tags", { signal: ctrl.signal });
      clearTimeout(t);
      return r.ok;
    } catch { return false; }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function run() {
      const ollamaOk = await checkOllama();
      let backendOk = false;
      let orchestratorOk = false;
      let memoryOk = false;

      // GET /system/health is the single source of truth for backend-side
      // component status (backend/ollama/faiss/orchestrator) — see
      // controller.py's app.state.orchestrator. If it's reachable we trust
      // it completely and skip the older per-endpoint probes below.
      try {
        const r = await fetch(`${API_BASE}/system/health`);
        if (r.ok) {
          const h = await r.json();
          backendOk = true;
          orchestratorOk = !!h.orchestrator;
          memoryOk = !!h.faiss;
        }
      } catch { /* /system/health not deployed yet — fall through */ }

      // Fallback path for a backend that hasn't picked up /system/health yet,
      // so health reporting doesn't silently go dark during the rollout.
      if (!backendOk) {
        try { const r = await fetch(`${API_BASE}/health`); backendOk = r.ok; } catch { backendOk = false; }
      }
      if (!memoryOk) {
        try { const r = await fetch(`${API_BASE}/memory/stats`); memoryOk = r.ok; } catch { memoryOk = false; }
      }

      // Stability: require 2 consecutive failures to mark offline, 2 consecutive successes to mark online
      const allChecksOk = ollamaOk && memoryOk && backendOk && orchestratorOk;
      const ref = healthStabilityRef.current;
      if (allChecksOk) {
        ref.consecutiveSuccesses += 1;
        ref.consecutiveFailures = 0;
      } else {
        ref.consecutiveFailures += 1;
        ref.consecutiveSuccesses = 0;
      }

      // Determine stable state
      let stableOnline = ref.lastStableState;
      if (ref.lastStableState === null) {
        // First check - use current result
        stableOnline = allChecksOk;
      } else if (ref.lastStableState === true && ref.consecutiveFailures >= 2) {
        stableOnline = false;
      } else if (ref.lastStableState === false && ref.consecutiveSuccesses >= 2) {
        stableOnline = true;
      }
      ref.lastStableState = stableOnline;

      if (!cancelled) {
        setHealthChecks([
          { label: "Ollama", ok: ollamaOk },
          { label: "FAISS", ok: memoryOk },
          { label: "FastAPI", ok: backendOk },
          { label: "Orchestrator", ok: orchestratorOk },
        ]);
        // Backend-reachability fallback for apiOnline: a successful
        // /chat round trip (see runQuery) is the strongest signal, but
        // this poll is what confirms/corrects apiOnline when no chat has
        // happened recently, and what eventually flips it false if the
        // backend genuinely goes down (via markApiFailure's 2-consecutive
        // threshold) — never on a single blip.
        if (backendOk) markApiOnline();
        else markApiFailure();
      }
    }
    run();
    const id = setInterval(run, 15000);
    return () => { cancelled = true; clearInterval(id); };
  }, [checkOllama, markApiOnline, markApiFailure]);


  // Claude/ChatGPT-style auto-scroll: always keep the newest prompt + answer in view
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  const setDebugFlag = useCallback(async (key, value) => {
    setDebugFlags((f) => ({ ...f, [key]: value }));
    try {
      await fetch(`${API_BASE}/session/debug-flags`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: SESSION_ID, [key]: value }),
      });
    } catch { /* best-effort */ }
  }, []);

  /* ---- streamed chat via /chat (SSE) with graceful offline fallback ---- */

  const runQuery = useCallback(async (query) => {
    const file = attachment;
    const isMemoryIntent = !!(file && MEMORY_INTENT_RE.test(query));
    const displayQuery = file ? `${query}\n[attached: ${file.name}]` : query;
    addMessage({ role: "user", kind: "text", text: displayQuery });
    setAttachment(null);
    const msgId = uid();
    setSending(true);
    setCoreState("thinking");

    /* --- Attachment → memory ingestion ---
       When the user attaches a file with memory-intent phrasing we upload it
       to POST /memory/index first (chunk → embed → FAISS), surface a toast,
       then hand a cleaned query to /chat so the orchestrator's RAG retrieves
       the freshly-indexed content and answers the user's question. */
     let chatQuery = query;
     let preContext = null;
     if (isMemoryIntent) {
      setCoreState("searching_memory");
      const formData = new FormData();
      formData.append("file", file);
      formData.append("source", file.name);
      formData.append("query", query);
      try {
        const indexResp = await fetch(`${API_BASE}/memory/index`, {
          method: "POST", body: formData,
        });
         if (indexResp.ok) {
           const indexData = await indexResp.json();
           if (indexData.context) preContext = indexData.context;
           toast({
             title: "Memory updated",
             description: `${file.name} added • ${indexData.chunks_indexed} chunks indexed`,
             variant: "success",
           });
           const topic = file.name.replace(/\.[^.]+$/, "");
           const cleanedQuery = query.replace(new RegExp(escapeRegExp(file.name), "gi"), "that file");
           let questionPart = cleanedQuery;
           const conjMatch = cleanedQuery.match(/\b(?:then|after that|once that's done|next),?\s+/i);
           if (conjMatch) {
             questionPart = cleanedQuery.slice(conjMatch.index + conjMatch[0].length).trim();
           }
           chatQuery = `The file "${topic}" was just added to memory. ${questionPart}`;

        } else {
          toast({
            title: "Indexing failed",
            description: `Could not add ${file.name} to memory (HTTP ${indexResp.status}).`,
            variant: "error",
          });
        }
      } catch (e) {
        toast({
          title: "Indexing failed",
          description: e.message || "Connection error.",
          variant: "error",
        });
      }
    }

    setMessages((m) => [...m, { id: msgId, role: "assistant", kind: "text", text: "", streaming: true }]);

    try {
      const resp = await fetch(`${API_BASE}/chat`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: SESSION_ID, query: chatQuery, stream: true, context: preContext }),
      });
      if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
      // A response that got this far already proves the backend,
      // orchestrator, and model path are all functioning — mark AURA
      // online immediately rather than waiting on the /ws socket or the
      // next health poll (see audit root cause 1 / item 4).
      markApiOnline();

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "", finalText = "";
      setCoreState("answering");

      // eslint-disable-next-line no-constant-condition
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";
        for (const frame of frames) {
          if (frame.startsWith("event: done")) continue;
          const line = frame.split("\n").find((l) => l.startsWith("data: "));
          if (!line) continue;
          finalText += line.slice(6).replace(/\\n/g, "\n");
          setMessages((m) => m.map((msg) => msg.id === msgId ? { ...msg, text: finalText, streaming: true } : msg));
        }
      }
      setMessages((m) => m.map((msg) => msg.id === msgId ? { ...msg, text: finalText, streaming: false } : msg));

      if (audioEnabled && finalText) {
        speakOnPC(finalText);
      }
    } catch (e) {
      markApiFailure();
      setMessages((m) => m.map((msg) => msg.id === msgId ? {
        ...msg, streaming: false,
        text: `Can't reach the AURA backend on :8000 (${e.message}). Start the local API to chat live — meanwhile the memory and health panels on the left still work offline.`,
      } : msg));
    } finally {
      setSending(false);
      setCoreState("idle");
    }
  }, [addMessage, attachment, toast, audioEnabled, markApiOnline, markApiFailure]);

  const handleFeedback = useCallback((messageId, value) => {
    toast({ title: value === "up" ? "Thanks for the feedback" : "Noted — thanks", description: value === "up" ? "Glad that helped." : "I'll factor that in.", variant: "default", duration: 2600 });
  }, [toast]);

  const handleSend = useCallback((text) => {
    const t = text.trim();
    if (t.startsWith("/")) {
      const cmd = t.slice(1).toLowerCase();
      if (cmd === "memory") return runMemoryReport();
      if (cmd === "health") return runHealthReport();
      if (cmd === "agents") return runQuery("List active agents and their current tasks.");
      if (cmd === "models") return runQuery("What models are currently loaded?");
      if (cmd === "system") return runQuery("Give me a summary of current system resource usage.");
    }
    runQuery(t);
  }, [runMemoryReport, runHealthReport, runQuery]);

  const modeLabel = modelRoute === "moe" ? "Reasoning" : modelRoute === "hybrid" ? "Hybrid" : "Fast";

  // ---- Focus Mode core geometry ----
  // The core's wrapper is always position:fixed (see render below) so it can
  // animate smoothly from its docked HUD slot to a centered, enlarged Focus
  // Mode position without ever unmounting the WebGL canvas inside it.
  const normalCoreSize = messages.length === 0 ? 340 : 180;
  const focusCoreSize = 440;
  const coreVisibleEffective = focusMode || coreAutoVisible;
  const coreWrapStyle = focusMode
    ? {
        position: "fixed", top: "50%", left: "50%", transform: coreVisibleEffective ? "translate(-50%, -50%)" : "translate(-50%, -50%) scale(0.86)",
        width: focusCoreSize, height: focusCoreSize, zIndex: 130, cursor: "grab",
        opacity: coreVisibleEffective ? 1 : 0,
        transition: "top .55s cubic-bezier(.22,1,.36,1), left .55s cubic-bezier(.22,1,.36,1), width .55s cubic-bezier(.22,1,.36,1), height .55s cubic-bezier(.22,1,.36,1), transform .55s cubic-bezier(.22,1,.36,1), opacity 380ms ease",
      }
    : {
        position: "fixed", top: coreVisibleEffective ? 76 : -160, left: `calc(${LEFT_PANEL_WIDTH}px + (100vw - ${LEFT_PANEL_WIDTH}px) / 2)`, transform: coreVisibleEffective ? "translateX(-50%)" : "translateX(-50%) scale(0.86)",
        width: normalCoreSize, height: normalCoreSize, zIndex: 5, cursor: "grab",
        opacity: coreVisibleEffective ? 1 : 0,
        pointerEvents: coreVisibleEffective ? "auto" : "none",
        transition: "top .5s cubic-bezier(.22,1,.36,1), left .5s cubic-bezier(.22,1,.36,1), width .45s ease, height .45s ease, transform .5s cubic-bezier(.22,1,.36,1), opacity 380ms ease",
      };

  return (
    <div style={{
      background: `radial-gradient(ellipse 90% 60% at 50% -10%, rgba(20,60,120,0.22) 0%, transparent 60%), radial-gradient(ellipse 70% 50% at 100% 100%, rgba(0,180,190,0.08) 0%, transparent 60%), ${COLORS.bg}`,
      color: COLORS.text, width: "100vw", height: "100vh", display: "flex", flexDirection: "column",
      overflow: "hidden", boxSizing: "border-box", margin: 0, padding: 0,
    }}>
      <style>{`
        :root {
          /* Easy tuning: left HUD panel base text size */
          --left-panel-font-size: 14px;
          /* Easy tuning: AURA Core auto-hide delay */
          --aura-core-auto-hide-delay: 4000ms;
        }
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;700&display=swap');
        * { box-sizing: border-box; }
        html, body, #root { margin: 0; padding: 0; width: 100%; height: 100%; max-width: none; }
        ::-webkit-scrollbar { width: 8px; height: 8px; }
        ::-webkit-scrollbar-thumb { background: ${COLORS.borderSoft}; border-radius: 4px; }
        ::-webkit-scrollbar-track { background: transparent; }
        textarea::placeholder { color: ${COLORS.textFaint}; }

        .aura-hover { transition: border-color .18s ease, box-shadow .18s ease, background .18s ease, transform .18s ease; }
        .aura-hover:hover {
          border-color: ${COLORS.secondary} !important;
          box-shadow: 0 0 20px rgba(0,234,255,0.45);
        }
        .aura-hover-lift:hover { transform: translateY(-1px); }

        .aura-mic-icon { width: 22px; height: 22px; stroke-width: 2; color: currentColor; transition: filter .18s ease; }
        .aura-mic-button:hover .aura-mic-icon { filter: drop-shadow(0 0 8px rgba(0,234,255,0.7)); }

        @keyframes aura-toast-in { from { opacity: 0; transform: translateX(16px); } to { opacity: 1; transform: translateX(0); } }
        .aura-toast-in { animation: aura-toast-in .22s ease-out; }

        .aura-scroll-area { scrollbar-width: thin; scrollbar-color: ${COLORS.borderSoft} transparent; }

        @keyframes aura-focus-report-in { from { opacity: 0; transform: translate(-50%, 10px); } to { opacity: 1; transform: translate(-50%, 0); } }

        .aura-panel-title { color: ${COLORS.text}; font-family: ${MONO}; font-size: calc(var(--left-panel-font-size) * 0.92); font-weight: 700; letter-spacing: 1.6px; text-transform: uppercase; }
        .aura-left-panel { font-size: var(--left-panel-font-size); }
        .aura-core-wrap { transition: opacity 380ms ease, transform 420ms cubic-bezier(.22,1,.36,1), visibility 380ms ease; will-change: opacity, transform; }
      `}</style>

      <div
        onMouseEnter={showCore}
        onMouseLeave={scheduleHide}
        onMouseMove={showCore}
      >
        <TopBar
          modelName={metrics.model_name || "Qwen3.5 9B"}
          mode={modeLabel}
          online={apiOnline}
          latency={latency}
          agentsActive={coreState === "idle" ? 0 : 1}
          debugMode={debugMode}
          onToggleDebug={() => setDebugMode((d) => !d)}
          audioEnabled={audioEnabled}
          onToggleAudio={toggleAudioEnabled}
          onSwap={onSwap}
        />
      </div>

      <div style={{ display: "grid", gridTemplateColumns: `${LEFT_PANEL_WIDTH}px 1fr`, flex: 1, minHeight: 0 }}>
        {/* Left sidebar */}
        <div className="aura-left-panel" style={{ padding: 14, overflowY: "auto", borderRight: `1px solid ${COLORS.border}` }}>
          <SystemPanel metrics={metrics} apiOnline={apiOnline} onOpen={() => runQuery("Give me a summary of current system resource usage.")} />
          <ClaudePanel sessions={claudeSessions} expandedId={expandedTaskId} onToggle={(id)=>setExpandedTaskId((prev)=>prev===id?null:id)} onContinue={handleClaudeContinue} />
          <MemoryPanel stats={memoryStats} onOpen={runMemoryReport} />
          <CapabilitiesPanel
            items={capabilities}
            tools={capData.tools}
            skills={capData.skills}
            status={capStatus}
            onOpen={(cap) => runCapabilityDetail(cap.label, sidebarCapabilityDetail(cap.key), cap.active ? "online" : "offline")}
            onOpenTools={runToolsReport}
            onOpenSkills={runSkillsReport}
            onToolClick={openToolDetail}
            onSkillClick={openSkillDetail}
          />
          <HealthPanel checks={healthChecks} onOpen={runHealthReport} />

          {debugMode && (
            <SidebarSection title="Debug Controls">
              {[["force_moe", "Force MoE"], ["disable_tools", "Disable Tools"], ["disable_rag", "Disable RAG"]].map(([k, label]) => (
                <button key={k} onClick={() => setDebugFlag(k, !debugFlags[k])}
                  style={{
                    display: "flex", justifyContent: "space-between", width: "100%", padding: "7px 9px",
                    marginBottom: 6, borderRadius: 6, fontFamily: MONO, fontSize: 10, cursor: "pointer",
                    border: `1px solid ${debugFlags[k] ? COLORS.warning : COLORS.border}`,
                    background: debugFlags[k] ? "#2A210633" : "transparent",
                    color: debugFlags[k] ? COLORS.warning : COLORS.textDim,
                  }}
                >
                  <span>{label}</span><span>{debugFlags[k] ? "ON" : "OFF"}</span>
                </button>
              ))}
            </SidebarSection>
          )}
        </div>

        {/* Chat workspace */}
        <div style={{ display: "flex", flexDirection: "column", minHeight: 0, position: "relative" }}>
          {/* Flow spacer — reserves Core's layout space only when Core is visible.
              When Core slides under TopBar (auto-hide), spacer collapses so chat expands. */}
          <div style={{
            display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
            padding: coreVisibleEffective ? (messages.length === 0 ? "8px 0 0" : "6px 0 0") : "0",
            transition: "padding .4s ease",
            overflow: "hidden",
          }}>
            <div style={{ width: normalCoreSize, height: coreVisibleEffective ? normalCoreSize : 0, opacity: coreVisibleEffective ? 1 : 0, overflow: "hidden", transition: "width .45s ease, height .45s ease, opacity .3s ease" }} />
            <div style={{
              display: "flex", alignItems: "center", gap: 8, marginTop: coreVisibleEffective ? 4 : 0, height: coreVisibleEffective ? "auto" : 0, overflow: "hidden",
              opacity: coreVisibleEffective && !focusMode ? 1 : 0, transition: "opacity .3s ease, height .3s ease, margin .3s ease",
            }}>
              <div style={{ fontFamily: MONO, fontSize: 10, letterSpacing: 1.5, color: stateColor(coreState) }}>{stateLabel(coreState)}</div>
              {coreState === "thinking" && <ThinkingBar />}
            </div>
          </div>

          {/* Chat content — dims and blurs behind the core when Focus Mode is
              active, per the Focus Mode spec (chat stays mounted, never removed). */}
          <div style={{
            flex: 1, display: "flex", flexDirection: "column", minHeight: 0,
            filter: focusMode ? "blur(7px) brightness(0.55)" : "none",
            opacity: focusMode ? 0.45 : 1,
            transition: "filter .45s ease, opacity .45s ease",
            pointerEvents: focusMode ? "none" : "auto",
          }}>
            {messages.length === 0 ? (
              <StartScreen onSuggestion={handleSuggestion} />
            ) : (
              <div style={{ flex: 1, overflowY: "auto", padding: "8px 5% 100px", width: "100%" }}>
                {messages.map((m) => <ChatMessage key={m.id} m={m} onFeedback={handleFeedback} onRevealTick={() => chatEndRef.current?.scrollIntoView({ block: "end" })} onAnswer={(ans) => runQuery(ans)} />)}
                <div ref={chatEndRef} />
              </div>
            )}

            <div style={{ width: "100%", padding: "0 5%" }}>
              <CommandInput
                ref={commandInputRef}
                onSend={handleSend}
                sending={sending}
                attachment={attachment}
                onAttach={setAttachment}
                onRemoveAttachment={() => setAttachment(null)}
                onVoiceState={(vs) => {
                  // Real recorder lifecycle -> real Core state, not a cosmetic
                  // green flag. "recording" reuses the existing listening
                  // (neon) state, "sending" reuses thinking (transcribing),
                  // everything else settles back to idle.
                  if (vs === "recording") setCoreState("listening");
                  else if (vs === "sending") setCoreState("thinking");
                  else setCoreState("idle");
                }}
              />
            </div>
          </div>
        </div>
      </div>

      {/* ---- Focus Mode backdrop ----
          Always mounted (never conditionally unmounted) so it can fade in/out
          smoothly; clicking it anywhere outside the core/report exits Focus
          Mode, per "Option 2 — Click Outside the Orbital System". */}
      <div
        onClick={exitFocusMode}
        style={{
          position: "fixed", inset: 0, zIndex: 110,
          background: "rgba(3,5,10,0.6)",
          backdropFilter: focusMode ? "blur(2px)" : "none",
          opacity: focusMode ? 1 : 0,
          pointerEvents: focusMode ? "auto" : "none",
          transition: "opacity .45s ease",
        }}
      />

      {/* ---- AURA Core — the single, never-remounted WebGL instance. Its
          wrapper is always position:fixed; only the coordinates/size in
          coreWrapStyle change between the docked HUD slot and Focus Mode. ---- */}
      <div
        className="aura-core-wrap"
        style={coreWrapStyle}
        onMouseEnter={showCore}
        onMouseLeave={scheduleHide}
        onMouseMove={showCore}
      >
        <AuraCore3D
          state={coreState}
          activeSatellites={activeSatellites}
          onCapabilityClick={handleCapabilityClick}
          onCoreClick={handleCoreClick}
          selectedOrbId={selectedOrbId}
          focusMode={focusMode}
          capabilityStatus={capabilityStatus}
        />
      </div>

      {/* ---- Focus Mode status label ----
          Focus Mode is exploration-only — it never displays a report. This
          just reflects the orbital system's state, and briefly announces the
          hand-off to chat the moment an orb is selected. */}
      {focusMode && (
        <div style={{
          position: "fixed", top: "calc(50% + 250px)", left: "50%", transform: "translateX(-50%)",
          zIndex: 125, textAlign: "center", pointerEvents: "none",
          animation: "aura-focus-report-in .35s ease-out",
        }}>
          <div style={{ fontFamily: MONO, fontSize: 10, letterSpacing: 1.5, color: stateColor(coreState) }}>
            {selectedOrbId ? `Opening ${selectedOrbId.toUpperCase()} report…` : stateLabel(coreState)}
          </div>
          {!selectedOrbId && (
            <div style={{ fontFamily: SANS, fontSize: 11.5, color: COLORS.textFaint, marginTop: 6 }}>
              Select a capability orb, or click outside to return.
            </div>
          )}
        </div>
      )}
    </div>
  );
}
