import * as React from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Feather } from "lucide-react";
import { cn } from "@/lib/utils";
import { PAINTED } from "./painted";
import { landscapeUrl } from "./landscape";

/* ------------------------------------------------------------------ Tagore
   Every line below is quoted from Rabindranath Tagore's own English works
   (all in the public domain), with the book it comes from. */
export const TAGORE: { text: string; source: string }[] = [
  { text: "Let your life lightly dance on the edges of Time like dew on the tip of a leaf.", source: "Stray Birds" },
  { text: "Clouds come floating into my life, no longer to carry rain or usher storm, but to add color to my sunset sky.", source: "Stray Birds" },
  { text: "If you shed tears when you miss the sun, you also miss the stars.", source: "Stray Birds" },
  { text: "The butterfly counts not months but moments, and has time enough.", source: "Fireflies" },
  { text: "Faith is the bird that feels the light and sings when the dawn is still dark.", source: "Fireflies" },
  { text: "Trees are the earth's endless effort to speak to the listening heaven.", source: "Fireflies" },
  { text: "The song that I came to sing remains unsung to this day.", source: "Gitanjali" },
  { text: "Where the mind is without fear and the head is held high; where knowledge is free.", source: "Gitanjali" },
  { text: "The same stream of life that runs through my veins night and day runs through the world and dances in rhythmic measures.", source: "Gitanjali" },
  { text: "Stray birds of summer come to my window to sing and fly away.", source: "Stray Birds" },
];

const reduced = () => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** One Tagore line at a time, drifting in and out like a breath of wind. */
export function TagoreQuote({ variant = "card", interval = 9000, start, className }: { variant?: "hero" | "card" | "inline"; interval?: number; start?: number; className?: string }) {
  const [i, setI] = React.useState(() => start ?? Math.floor(Math.random() * TAGORE.length));
  React.useEffect(() => {
    if (reduced()) return;
    const t = window.setInterval(() => setI((n) => (n + 1) % TAGORE.length), interval);
    return () => window.clearInterval(t);
  }, [interval]);
  const q = TAGORE[i];
  const big = variant === "hero";
  return (
    <figure className={cn("relative", variant === "card" && "breeze-card rounded-2xl p-6", className)}>
      {variant !== "inline" && <Feather className={cn("mb-3 text-emerald-300/80", big ? "size-6" : "size-4")} />}
      <div className={cn("relative", big ? "min-h-[9.5rem] md:min-h-[8rem]" : variant === "card" ? "min-h-[7.5rem]" : "min-h-[3.5rem]")}>
        <AnimatePresence mode="wait">
          <motion.blockquote
            key={i}
            initial={{ opacity: 0, x: -18, filter: "blur(6px)" }}
            animate={{ opacity: 1, x: 0, filter: "blur(0px)" }}
            exit={{ opacity: 0, x: 22, filter: "blur(6px)" }}
            transition={{ duration: 0.9, ease: [0.22, 1, 0.36, 1] }}
          >
            <p className={cn("font-serif italic leading-snug text-ink", big ? "text-2xl md:text-[2rem]" : variant === "card" ? "text-lg" : "text-base")}>
              “{q.text}”
            </p>
            <figcaption className={cn("mt-3 flex items-center gap-2 text-muted-foreground", big ? "text-sm" : "text-xs")}>
              <span className="h-px w-6 bg-emerald-300/50" />
              Gurudev Rabindranath Tagore · <span className="italic">{q.source}</span>
            </figcaption>
          </motion.blockquote>
        </AnimatePresence>
      </div>
      {variant !== "inline" && (
        <div className="mt-4 flex gap-1.5">
          {TAGORE.map((_, n) => (
            <button key={n} aria-label={`Quote ${n + 1}`} onClick={() => setI(n)} className={cn("h-1 rounded-full transition-all duration-500", n === i ? "w-6 bg-emerald-300" : "w-1.5 bg-white/15 hover:bg-white/30")} />
          ))}
        </div>
      )}
    </figure>
  );
}

/* ------------------------------------------------------------------ the breeze
   A slow aurora that drifts, and a few leaves and petals carried across the page.
   Pure CSS animation (cheap on the CPU), hidden for people who prefer reduced motion. */
const LEAVES = Array.from({ length: 14 }, (_, k) => ({
  top: (k * 53) % 92 + 2,
  delay: -((k * 7.3) % 38),
  dur: 26 + ((k * 11) % 22),
  size: 8 + ((k * 5) % 10),
  sway: 4 + (k % 4) * 1.5,
  kind: k % 3,
  hue: k % 4,
}));
const LEAF_COLORS = ["#7fb89a", "#a9cf8f", "#e0a96d", "#e9a3b4"];

export function BreezeBackground() {
  const [art, setArt] = React.useState<string | null>(null);
  React.useEffect(() => {
    // Paint after first render so the page appears immediately; cached after the first visit.
    const go = () => setArt(landscapeUrl());
    const idle = (window as unknown as { requestIdleCallback?: (f: () => void) => number }).requestIdleCallback;
    if (idle) idle(go);
    else window.setTimeout(go, 50);
  }, []);
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
      {/* an original oil-painting-style landscape, painted in the browser (see landscape.ts) */}
      <div className="absolute inset-0" style={{ backgroundImage: PAINTED.sky, backgroundSize: "100% 100%" }} />
      {art && (
        <motion.div
          className="painting-drift absolute -inset-[3%] bg-cover bg-center"
          style={{ backgroundImage: `url(${art})` }}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 1.6 }}
        />
      )}
      {/* a pale wash so text stays readable, like a print behind glass */}
      <div className="absolute inset-0 bg-[linear-gradient(180deg,rgba(250,247,242,0.62)_0%,rgba(250,247,242,0.48)_45%,rgba(250,247,242,0.38)_100%)]" />
      <div className="absolute inset-0 opacity-[0.35] mix-blend-multiply" style={{ backgroundImage: PAINTED.grain }} />
      <div className="motion-safe-only">
        {LEAVES.map((l, k) => (
          <span key={k} className="leaf-track" style={{ top: `${l.top}%`, animationDuration: `${l.dur}s`, animationDelay: `${l.delay}s` }}>
            <span className="leaf-sway" style={{ animationDuration: `${l.sway}s` }}>
              <svg width={l.size} height={l.size} viewBox="0 0 20 20" style={{ opacity: 0.7 }}>
                {l.kind === 0 ? (
                  <path d="M2 18C2 8 8 2 18 2C18 12 12 18 2 18Z M2 18L12 8" fill={LEAF_COLORS[l.hue]} stroke="rgba(60,45,20,0.25)" strokeWidth="0.8" />
                ) : l.kind === 1 ? (
                  <ellipse cx="10" cy="10" rx="9" ry="5" fill={LEAF_COLORS[l.hue]} />
                ) : (
                  <path d="M10 1C13 6 13 14 10 19C7 14 7 6 10 1Z" fill={LEAF_COLORS[l.hue]} />
                )}
              </svg>
            </span>
          </span>
        ))}
      </div>
    </div>
  );
}

/** A thin footer with a Tagore line, shown on every page. */
export function BreezeFooter() {
  return (
    <footer className="relative mt-10 border-t hairline">
      <div className="container flex flex-col items-center gap-3 py-10 text-center">
        <TagoreQuote variant="inline" interval={12000} className="max-w-2xl" />
        <div className="text-xs text-muted-foreground/70">BookPilot AI · runs on your own computer · your book, your Amazon account, your approval</div>
      </div>
    </footer>
  );
}
