import * as React from "react";
import { motion } from "framer-motion";
import { BookOpen, Download, ExternalLink, Library } from "lucide-react";
import { cn } from "@/lib/utils";
import { Dialog } from "@/components/ui/primitives";
import { Button } from "@/components/ui/button";

/* The ten books from "The Top Ten: Writers Pick Their Favorite Books" (ed. J. Peder Zane, 2007),
   for which 125 leading authors ranked their favourite books. The covers are our own
   typographic designs in the spirit of each book — not reproductions of any edition's artwork. */
interface Classic {
  title: string;
  author: string;
  year: string;
  bg: string;       // CSS background
  ink: string;      // title colour
  accent: string;   // rules and motif colour
  motif: React.ReactNode;
  font?: "serif" | "sans" | "caps";
  about: string;
  /** Project Gutenberg ebook number: the book is in the public domain and free to read there. */
  gutenberg?: number;
  gutenbergSearch?: string;
  edition?: string;
}

const GUT = "https://www.gutenberg.org/ebooks/";
export const readUrl = (b: Classic) => b.gutenberg ? `https://www.gutenberg.org/cache/epub/${b.gutenberg}/pg${b.gutenberg}-images.html` : b.gutenbergSearch ? `${GUT}search/?query=${encodeURIComponent(b.gutenbergSearch)}` : null;
export const formatsUrl = (b: Classic) => b.gutenberg ? `${GUT}${b.gutenberg}` : null;
const libraryUrl = (b: Classic) => `https://openlibrary.org/search?q=${encodeURIComponent(b.title + " " + b.author)}`;

const M = {
  rails: (c: string) => (
    <g stroke={c} strokeWidth="1.4" fill="none">
      <path d="M20 100 L45 40 M80 100 L55 40" />
      {[0, 1, 2, 3, 4].map((i) => <path key={i} d={`M${24 + i * 3} ${92 - i * 12} H${76 - i * 3}`} />)}
      <circle cx="50" cy="30" r="5" fill={c} opacity=".85" />
      <circle cx="50" cy="30" r="10" opacity=".35" />
    </g>
  ),
  flower: (c: string) => (
    <g fill="none" stroke={c} strokeWidth="1.3">
      {[0, 60, 120, 180, 240, 300].map((r) => <ellipse key={r} cx="50" cy="52" rx="7" ry="17" transform={`rotate(${r} 50 68) translate(0 -2)`} />)}
      <circle cx="50" cy="68" r="4" fill={c} />
      <path d="M50 75 C48 88 52 96 50 108" />
    </g>
  ),
  snow: (c: string) => (
    <g stroke={c} strokeWidth="1.4" strokeLinecap="round">
      {[0, 60, 120].map((r) => <path key={r} d="M50 42 V94 M44 48 L50 54 L56 48 M44 88 L50 82 L56 88" transform={`rotate(${r} 50 68)`} />)}
      <path d="M14 104 H86" opacity=".5" />
    </g>
  ),
  butterfly: (c: string) => (
    <g fill={c} opacity=".9">
      <path d="M50 66 C38 44 20 46 24 62 C27 74 42 72 50 68 Z" />
      <path d="M50 66 C62 44 80 46 76 62 C73 74 58 72 50 68 Z" />
      <path d="M50 69 C40 76 32 88 40 90 C46 92 49 80 50 72 Z" opacity=".75" />
      <path d="M50 69 C60 76 68 88 60 90 C54 92 51 80 50 72 Z" opacity=".75" />
      <rect x="49" y="58" width="2" height="22" rx="1" fill="#1b1b1b" opacity=".6" />
    </g>
  ),
  river: (c: string) => (
    <g fill="none" stroke={c} strokeWidth="1.4" strokeLinecap="round">
      {[0, 1, 2, 3].map((i) => <path key={i} d={`M12 ${70 + i * 9} q9 -5 19 0 t19 0 t19 0 t19 0`} opacity={1 - i * 0.18} />)}
      <path d="M36 64 h28 l-4 -5 h-20 z" fill={c} />
      <path d="M50 59 V38 l11 13 h-11" />
    </g>
  ),
  crown: (c: string) => (
    <g fill="none" stroke={c} strokeWidth="1.4" strokeLinejoin="round">
      <path d="M28 82 L32 52 L42 66 L50 46 L58 66 L68 52 L72 82 Z" />
      <path d="M28 88 H72" />
      <circle cx="50" cy="42" r="2.5" fill={c} />
      <circle cx="32" cy="49" r="2" fill={c} />
      <circle cx="68" cy="49" r="2" fill={c} />
    </g>
  ),
  greenLight: (c: string) => (
    <g>
      <circle cx="74" cy="50" r="14" fill={c} opacity=".18" />
      <circle cx="74" cy="50" r="4" fill={c} />
      <g stroke="#e8d9a8" strokeWidth="1.2" opacity=".55" fill="none">
        {[0, 1, 2, 3].map((i) => <path key={i} d={`M8 ${68 + i * 8} q10 -3 20 0 t20 0 t20 0 t20 0 t20 0`} />)}
      </g>
      <path d="M74 58 V100" stroke={c} strokeWidth="1" opacity=".5" strokeDasharray="2 3" />
    </g>
  ),
  teacup: (c: string) => (
    <g fill="none" stroke={c} strokeWidth="1.4" strokeLinecap="round">
      <path d="M30 62 H66 C66 80 58 88 48 88 C38 88 30 80 30 62 Z" />
      <path d="M66 66 C76 66 76 78 64 79" />
      <path d="M22 92 H76" />
      <path d="M42 54 c-4 -6 4 -8 0 -14 M52 54 c-4 -6 4 -8 0 -14" opacity=".6" />
      <path d="M34 96 c6 4 24 4 30 0" opacity=".5" />
    </g>
  ),
  seagull: (c: string) => (
    <g fill="none" stroke={c} strokeWidth="1.8" strokeLinecap="round">
      <path d="M22 60 q14 -14 28 0 q14 -14 28 0" />
      <path d="M38 80 q6 -6 12 0 q6 -6 12 0" opacity=".6" strokeWidth="1.3" />
      <path d="M12 100 H88" opacity=".4" strokeWidth="1" />
    </g>
  ),
  spires: (c: string) => (
    <g fill="none" stroke={c} strokeWidth="1.3" strokeLinejoin="round">
      <path d="M14 100 V78 H26 V100 M30 100 V64 L37 48 L44 64 V100 M48 100 V72 H62 V100 M66 100 V58 L72 42 L78 58 V100" />
      <path d="M8 100 H92" />
      <path d="M37 48 V40 M72 42 V34" />
    </g>
  ),
};

export const CLASSICS: Classic[] = [
  { title: "Anna Karenina", author: "Leo Tolstoy", year: "1878", bg: "linear-gradient(160deg,#3a0d14 0%,#6b1521 55%,#2a0a10 100%)", ink: "#f6e7cf", accent: "#e8b86b", motif: M.rails("#e8b86b") , about: "A married woman's love affair in imperial Russia, told beside Levin's search for a life that means something.", gutenberg: 1399, edition: "Constance Garnett's translation" },
  { title: "Madame Bovary", author: "Gustave Flaubert", year: "1857", bg: "linear-gradient(165deg,#f2e6d8 0%,#e8cfc3 100%)", ink: "#4a1d2c", accent: "#9c3d55", motif: M.flower("#9c3d55"), font: "serif" , about: "A doctor's wife in provincial France, starved of the romance she read about, trades her life away for it.", gutenberg: 2413, edition: "Eleanor Marx-Aveling's translation" },
  { title: "War and Peace", author: "Leo Tolstoy", year: "1869", bg: "linear-gradient(170deg,#0f1f3a 0%,#1d3a63 60%,#0b1629 100%)", ink: "#eef3fb", accent: "#c9d8ee", motif: M.snow("#c9d8ee"), font: "caps" , about: "Five Russian families through Napoleon's invasion: love, war and the question of what moves history.", gutenberg: 2600, edition: "Louise and Aylmer Maude's translation" },
  { title: "Lolita", author: "Vladimir Nabokov", year: "1955", bg: "linear-gradient(160deg,#f7d8d2 0%,#f1b9b0 100%)", ink: "#3b1a1a", accent: "#c0533f", motif: M.butterfly("#c0533f"), font: "sans" , about: "Nabokov's most famous novel, narrated by Humbert Humbert, one of literature's most notorious unreliable narrators." },
  { title: "Adventures of Huckleberry Finn", author: "Mark Twain", year: "1884", bg: "linear-gradient(170deg,#d9c497 0%,#b8975c 100%)", ink: "#2d2312", accent: "#3f5d6e", motif: M.river("#3f5d6e") , about: "A boy and an escaped enslaved man drift down the Mississippi, and the boy's conscience grows up on the way.", gutenberg: 76 },
  { title: "Hamlet", author: "William Shakespeare", year: "1603", bg: "linear-gradient(160deg,#121212 0%,#24201c 100%)", ink: "#efe6d2", accent: "#c9a14a", motif: M.crown("#c9a14a"), font: "caps" , about: "A prince told by his father's ghost to avenge a murder, and unable to stop thinking long enough to do it.", gutenberg: 1524 },
  { title: "The Great Gatsby", author: "F. Scott Fitzgerald", year: "1925", bg: "linear-gradient(175deg,#06121f 0%,#0b2236 60%,#061019 100%)", ink: "#f2deb0", accent: "#38e39a", motif: M.greenLight("#38e39a"), font: "caps" , about: "A self-made millionaire throws parties across the water from the woman he lost, in the summer of 1922.", gutenberg: 64317 },
  { title: "In Search of Lost Time", author: "Marcel Proust", year: "1913", bg: "linear-gradient(160deg,#e7ddc8 0%,#cfc0a2 100%)", ink: "#3a2f22", accent: "#7a5b3a", motif: M.teacup("#7a5b3a") , about: "A madeleine dipped in tea brings a whole childhood back, and with it, the novel. Volume one: Swann's Way.", gutenberg: 7178, edition: "Swann's Way, C. K. Scott Moncrieff's translation" },
  { title: "The Stories of Anton Chekhov", author: "Anton Chekhov", year: "1880s–1900s", bg: "linear-gradient(170deg,#cfe0e4 0%,#9ebdc6 100%)", ink: "#13303a", accent: "#24525f", motif: M.seagull("#24525f"), font: "sans" , about: "Short, quiet stories of ordinary people, from the master of the form, in Constance Garnett's translations.", gutenbergSearch: "Chekhov" },
  { title: "Middlemarch", author: "George Eliot", year: "1872", bg: "linear-gradient(165deg,#2f4a3a 0%,#4f6f55 100%)", ink: "#f3ecd9", accent: "#e4cf96", motif: M.spires("#e4cf96") , about: "A provincial English town in the 1830s, and a young woman who wants to do some good in the world.", gutenberg: 145 },
];

export function ClassicCover({ book, rank, className }: { book: Classic; rank?: number; className?: string }) {
  const caps = book.font === "caps";
  return (
    <div className={cn("relative aspect-[2/3] w-full overflow-hidden rounded-[6px] shadow-[0_18px_40px_-14px_rgba(0,0,0,0.75)]", className)} style={{ background: book.bg }}>
      {/* spine shading + paper grain */}
      <div className="absolute inset-y-0 left-0 w-3 bg-gradient-to-r from-black/35 via-black/10 to-transparent" />
      <div className="absolute inset-0 opacity-[0.08] mix-blend-overlay [background-image:radial-gradient(rgba(255,255,255,.9)_1px,transparent_1px)] [background-size:3px_3px]" />
      <div className="absolute inset-[7%] rounded-[3px] border" style={{ borderColor: book.accent + "66" }} />
      <div className="relative flex h-full flex-col items-center px-[11%] pb-[10%] pt-[12%] text-center">
        <div className="text-[0.55rem] tracking-[0.28em]" style={{ color: book.accent }}>{rank ? `No. ${rank}` : book.year}</div>
        <div
          className={cn("mt-[8%] leading-[1.08]", book.font === "sans" ? "font-sans font-semibold" : "font-serif font-semibold", caps && "uppercase tracking-[0.08em]")}
          style={{ color: book.ink, fontSize: book.title.length > 22 ? "0.86rem" : book.title.length > 12 ? "1rem" : "1.2rem" }}
        >
          {book.title}
        </div>
        <svg viewBox="0 0 100 110" className="my-auto w-[78%]">{book.motif}</svg>
        <div className="mx-auto mb-2 h-px w-8" style={{ background: book.accent }} />
        <div className="text-[0.6rem] uppercase tracking-[0.2em]" style={{ color: book.ink, opacity: 0.85 }}>{book.author}</div>
      </div>
    </div>
  );
}

/** The ten classics on a shelf, swaying gently as if a breeze passed through the room. */
export function ClassicShelf() {
  const [open, setOpen] = React.useState<Classic | null>(null);
  return (
    <div className="relative">
      <ReadDialog book={open} onClose={() => setOpen(null)} />
      <div className="grid grid-cols-2 gap-x-5 gap-y-10 sm:grid-cols-3 md:grid-cols-5">
        {CLASSICS.map((b, i) => (
          <motion.div
            key={b.title}
            initial={{ opacity: 0, y: 30, rotate: -4 }}
            whileInView={{ opacity: 1, y: 0, rotate: 0 }}
            viewport={{ once: true, margin: "-60px" }}
            transition={{ duration: 0.9, delay: (i % 5) * 0.08, ease: [0.22, 1, 0.36, 1] }}
            className="group"
          >
            <div className="sway" style={{ animationDelay: `${-i * 0.7}s`, animationDuration: `${6 + (i % 3)}s` }}>
              <motion.button type="button" onClick={() => setOpen(b)} aria-label={`Read ${b.title}`} whileHover={{ y: -10, rotateY: -14, rotateZ: -1.5 }} transition={{ type: "spring", stiffness: 180, damping: 16 }} style={{ transformPerspective: 900 }} className="relative block w-full text-left">
                <ClassicCover book={b} rank={i + 1} />
                <span className="absolute inset-x-3 bottom-3 flex items-center justify-center gap-1.5 rounded-full bg-paper/95 py-1.5 text-xs font-medium text-emerald-700 opacity-0 shadow-lg transition-opacity duration-300 group-hover:opacity-100">
                  <BookOpen className="size-3.5" /> {b.gutenberg || b.gutenbergSearch ? "Read free" : "About this book"}
                </span>
              </motion.button>
            </div>
            <div className="mt-3 text-center">
              <div className="truncate font-serif text-sm text-ink">{b.title}</div>
              <div className="text-xs text-muted-foreground">{b.author} · {b.year}</div>
              <button type="button" onClick={() => setOpen(b)} className="mt-1.5 inline-flex items-center gap-1 text-xs font-medium text-emerald-700 hover:underline">
                <BookOpen className="size-3" /> {b.gutenberg || b.gutenbergSearch ? "Read" : "About"}
              </button>
            </div>
          </motion.div>
        ))}
      </div>
    </div>
  );
}

function ReadDialog({ book, onClose }: { book: Classic | null; onClose: () => void }) {
  const b = book;
  const read = b ? readUrl(b) : null;
  const formats = b ? formatsUrl(b) : null;
  return (
    <Dialog open={!!b} onClose={onClose} title={b ? b.title : ""} wide>
      {b && (
        <div className="grid gap-6 sm:grid-cols-[180px_1fr]">
          <ClassicCover book={b} className="mx-auto w-40 sm:w-full" />
          <div>
            <div className="text-sm text-muted-foreground">{b.author} · {b.year}</div>
            <p className="mt-3 font-serif text-lg leading-relaxed text-ink">{b.about}</p>
            {read ? (
              <>
                <p className="mt-4 text-sm text-muted-foreground">
                  This book is in the public domain. Read it free at Project Gutenberg, the volunteer library of free ebooks{b.edition ? <> ({b.edition})</> : null}.
                </p>
                <div className="mt-5 flex flex-wrap gap-2">
                  <Button asChild className="rounded-full">
                    <a href={read} target="_blank" rel="noreferrer"><BookOpen /> {b.gutenberg ? "Read online" : "Find the stories"} <ExternalLink className="opacity-60" /></a>
                  </Button>
                  {formats && (
                    <Button asChild variant="outline" className="rounded-full">
                      <a href={formats} target="_blank" rel="noreferrer"><Download /> Kindle / EPUB download</a>
                    </Button>
                  )}
                </div>
              </>
            ) : (
              <>
                <p className="mt-4 text-sm text-muted-foreground">
                  This book is still under copyright, so it isn't free to read online. Borrow it from a library or buy a copy.
                </p>
                <Button asChild variant="outline" className="mt-5 rounded-full">
                  <a href={libraryUrl(b)} target="_blank" rel="noreferrer"><Library /> Find it at Open Library <ExternalLink className="opacity-60" /></a>
                </Button>
              </>
            )}
            <p className="mt-6 text-xs text-muted-foreground/80">Opens in a new tab and needs an internet connection.</p>
          </div>
        </div>
      )}
    </Dialog>
  );
}
