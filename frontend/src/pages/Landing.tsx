import { Link } from "react-router-dom";
import { motion } from "framer-motion";
import { ArrowRight, BookCheck, Bot, Clock3, FileScan, Feather, KeyRound, Layers, Palette, PenLine, ScanText, ShieldCheck, Sparkles, Upload, UserCheck, Wind } from "lucide-react";
import { Button } from "@/components/ui/button";
import { TagoreQuote } from "@/components/breeze";
import { ClassicCover, ClassicShelf, CLASSICS } from "@/components/classics";

const steps = [
  { icon: Upload, title: "Bring a PDF, or just an idea", text: "Upload a manuscript you own, or type a word, a phrase or a sentence and let the local AI write a short book." },
  { icon: ScanText, title: "Read & shape", text: "Text, headings, tables and images are lifted out. Scanned pages are OCR'd. Chapters find their places." },
  { icon: Palette, title: "Dress it", text: "Edit chapters, approve the title, blurb and keywords, and choose a cover made to Amazon's size." },
  { icon: BookCheck, title: "Bind & check", text: "A clean EPUB3 is built and tested with W3C EPUBCheck plus BookPilot's own content checks." },
  { icon: KeyRound, title: "Open your KDP", text: "You sign in to your own Amazon account in a real browser window. Your password never touches BookPilot." },
  { icon: UserCheck, title: "You say 'publish'", text: "BookPilot fills every KDP page and uploads the files. Nothing goes live until you approve it." },
];

const capabilities = [
  { icon: FileScan, title: "Reads any PDF", text: "PyMuPDF and pdfplumber for text, Tesseract only where a page is scanned." },
  { icon: Bot, title: "AI on your own machine", text: "A 1 GB Qwen model through Ollama. No API bills, nothing leaves your computer." },
  { icon: Layers, title: "Real EPUB3", text: "Navigation, landmarks, embedded images and cover, Kindle-friendly typography." },
  { icon: ShieldCheck, title: "KDP rules, checked", text: "File sizes, cover specs, price bands, rights and duplicates, from KDP's own help pages." },
];

const fade = { initial: { opacity: 0, y: 24 }, whileInView: { opacity: 1, y: 0 }, viewport: { once: true, margin: "-80px" }, transition: { duration: 0.9, ease: [0.22, 1, 0.36, 1] } } as const;

export default function Landing() {
  return (
    <main className="overflow-x-hidden">
      {/* ---------------------------------------------------------------- hero */}
      <section className="container relative pb-24 pt-14 md:pt-20">
        <div className="grid items-center gap-14 lg:grid-cols-[1.1fr_0.9fr]">
          <motion.div initial={{ opacity: 0, x: -20 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 1, ease: [0.22, 1, 0.36, 1] }}>
            <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-emerald-300/20 bg-emerald-300/[0.06] px-3.5 py-1.5 text-xs text-emerald-100 backdrop-blur">
              <Wind className="size-3.5 text-emerald-300" /> From a PDF to Amazon KDP, in about two hours
            </div>
            <h1 className="font-serif text-[3.4rem] font-semibold leading-[1.02] tracking-tight md:text-[5.2rem]">
              Your PDF.
              <br />
              <span className="font-normal italic text-ink/80">Your Book.</span>
              <br />
              <span className="text-breeze italic">Published.</span>
            </h1>
            <p className="mt-7 max-w-xl text-lg leading-relaxed text-muted-foreground">
              BookPilot turns a manuscript, or a single idea, into a finished Kindle ebook and carries it lightly through Amazon KDP. It runs in your own account, at your pace, and publishes only when you say so.
            </p>
            <div className="mt-9 flex flex-wrap gap-3">
              <Button asChild size="lg" className="rounded-full px-7">
                <Link to="/new"><Upload /> Start a book</Link>
              </Button>
              <Button asChild size="lg" variant="outline" className="rounded-full px-7 backdrop-blur">
                <Link to="/dashboard">Open your desk <ArrowRight /></Link>
              </Button>
            </div>
            <div className="mt-10 flex flex-wrap gap-x-6 gap-y-2 text-sm text-muted-foreground">
              <span className="flex items-center gap-2"><Clock3 className="size-4 text-emerald-300" /> 120-minute target</span>
              <span className="flex items-center gap-2"><PenLine className="size-4 text-emerald-300" /> Writes from a topic</span>
              <span className="flex items-center gap-2"><Sparkles className="size-4 text-emerald-300" /> Free, local AI</span>
            </div>
          </motion.div>

          {/* a book whose pages are turned by the wind */}
          <motion.div initial={{ opacity: 0, scale: 0.94 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 1.2, delay: 0.15, ease: [0.22, 1, 0.36, 1] }} className="relative mx-auto hidden w-full max-w-[420px] lg:block">
            <div className="absolute -inset-16 rounded-full bg-emerald-400/10 blur-3xl" />
            <div className="float-slow relative">
              <div className="absolute -left-24 top-16 w-36 rotate-[-10deg] opacity-80"><ClassicCover book={CLASSICS[6]} /></div>
              <div className="absolute -right-16 top-40 w-32 rotate-[9deg] opacity-80"><ClassicCover book={CLASSICS[1]} /></div>
              <div className="relative isolate mx-auto w-[300px]">
                <div className="relative aspect-[2/3] overflow-hidden rounded-lg bg-gradient-to-b from-[#0d2140] via-[#123059] to-[#0b1a33] shadow-[0_40px_80px_-30px_rgba(0,0,0,0.9)] ring-1 ring-amber-200/30">
                  <div className="absolute inset-4 rounded border border-amber-200/40" />
                  <div className="relative flex h-full flex-col items-center justify-between py-12 text-center">
                    <Feather className="size-8 text-amber-200/80" />
                    <div className="px-6">
                      <div className="font-serif text-3xl font-semibold leading-tight text-[#f5efe0]">The Book<br />You Carried</div>
                      <div className="mx-auto my-5 h-px w-16 bg-amber-200/70" />
                      <div className="font-serif text-sm italic text-[#f5efe0]/75">now on every Kindle</div>
                    </div>
                    <div className="text-[11px] font-semibold tracking-[0.35em] text-amber-200">YOUR NAME</div>
                  </div>
                </div>
                {/* loose pages carried off by the breeze */}
                {[0, 1, 2, 3].map((n) => (
                  <div key={n} className="sheet-fly absolute right-6 top-10 -z-10 h-40 w-28 rounded-sm bg-gradient-to-br from-[#f8f2e3] to-[#e9dfc6] shadow-[0_10px_24px_-10px_rgba(0,0,0,0.6)]" style={{ animationDelay: `${n * 2.2}s`, top: `${18 + n * 14}%` }}>
                    <div className="space-y-1.5 p-3 pt-5">
                      {Array.from({ length: 8 }, (_, k) => <div key={k} className="h-[2px] rounded bg-[#3a2f22]/20" style={{ width: `${65 + ((k * 13 + n * 7) % 35)}%` }} />)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </motion.div>
        </div>
      </section>

      {/* ---------------------------------------------------------------- Tagore */}
      <section className="container pb-24">
        <motion.div {...fade} className="breeze-card mx-auto max-w-4xl rounded-[2rem] px-8 py-10 md:px-14 md:py-14">
          <div className="mb-2 text-xs uppercase tracking-[0.25em] text-emerald-300/80">A word before we begin</div>
          <TagoreQuote variant="hero" interval={8000} start={0} />
        </motion.div>
      </section>

      {/* ---------------------------------------------------------------- classics */}
      <section className="container pb-28">
        <motion.div {...fade} className="mb-12 flex flex-wrap items-end justify-between gap-6">
          <div>
            <div className="mb-2 text-xs uppercase tracking-[0.25em] text-emerald-300/80">The company your book will keep</div>
            <h2 className="font-serif text-4xl font-semibold md:text-5xl">Ten books of all time</h2>
            <p className="mt-3 max-w-2xl text-muted-foreground">
              Chosen by 125 writers for <span className="italic">The Top Ten</span> (ed. J. Peder Zane, 2007). Every one began as pages on someone's desk. The covers are BookPilot's own designs, one for each.
            </p>
          </div>
        </motion.div>
        <ClassicShelf />
        <div className="mt-8 h-3 rounded-full bg-gradient-to-r from-transparent via-amber-200/20 to-transparent blur-[2px]" />
      </section>

      {/* ---------------------------------------------------------------- steps */}
      <section className="container pb-28">
        <motion.div {...fade} className="mb-10">
          <div className="mb-2 text-xs uppercase tracking-[0.25em] text-emerald-300/80">How it flows</div>
          <h2 className="font-serif text-4xl font-semibold md:text-5xl">Six quiet steps</h2>
          <p className="mt-3 text-muted-foreground">Each step does real work: no pretend progress bars, no made-up success.</p>
        </motion.div>
        <div className="grid gap-5 md:grid-cols-2 lg:grid-cols-3">
          {steps.map((s, i) => (
            <motion.div key={s.title} {...fade} transition={{ ...fade.transition, delay: i * 0.07 }} className="breeze-card lift rounded-3xl p-7">
              <div className="mb-5 flex items-center justify-between">
                <span className="flex size-11 items-center justify-center rounded-2xl bg-gradient-to-br from-emerald-300/20 to-teal-500/5 text-emerald-200 ring-1 ring-emerald-300/20"><s.icon className="size-5" /></span>
                <span className="font-serif text-4xl italic text-white/[0.07]">0{i + 1}</span>
              </div>
              <h3 className="font-serif text-xl font-semibold">{s.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{s.text}</p>
            </motion.div>
          ))}
        </div>
      </section>

      {/* ---------------------------------------------------------------- capabilities + honesty */}
      <section className="container grid gap-6 pb-24 lg:grid-cols-2">
        <div className="grid gap-4 sm:grid-cols-2">
          {capabilities.map((c, i) => (
            <motion.div key={c.title} {...fade} transition={{ ...fade.transition, delay: i * 0.06 }} className="lift rounded-3xl border hairline bg-white/[0.02] p-6 backdrop-blur">
              <c.icon className="mb-4 size-5 text-emerald-300" />
              <div className="font-serif text-lg font-semibold">{c.title}</div>
              <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">{c.text}</p>
            </motion.div>
          ))}
        </div>
        <motion.div {...fade} className="breeze-card rounded-3xl p-8">
          <div className="mb-3 flex items-center gap-2 text-amber-200"><KeyRound className="size-4" /><span className="text-xs font-medium uppercase tracking-[0.2em]">Before you start</span></div>
          <h3 className="font-serif text-2xl font-semibold">Real publishing needs your KDP account and your yes</h3>
          <ul className="mt-5 space-y-3.5 text-sm leading-relaxed text-muted-foreground">
            <li className="flex gap-3"><span className="mt-2 size-1.5 shrink-0 rounded-full bg-emerald-300" />An Amazon KDP account with tax and payment details completed, and the rights to your book.</li>
            <li className="flex gap-3"><span className="mt-2 size-1.5 shrink-0 rounded-full bg-emerald-300" />You sign in yourself in a visible browser. Codes, CAPTCHAs and identity checks stay with you.</li>
            <li className="flex gap-3"><span className="mt-2 size-1.5 shrink-0 rounded-full bg-emerald-300" />The final Publish happens only after your explicit confirmation. An upload is never called a publication.</li>
            <li className="flex gap-3"><span className="mt-2 size-1.5 shrink-0 rounded-full bg-emerald-300" />Two hours is a goal, not a promise. Amazon's review (usually up to 72 hours) comes after, and Amazon decides.</li>
          </ul>
        </motion.div>
      </section>

      {/* ---------------------------------------------------------------- closing */}
      <section className="container pb-20">
        <motion.div {...fade} className="relative overflow-hidden rounded-[2rem] border border-emerald-300/15 bg-gradient-to-br from-emerald-400/[0.12] via-transparent to-sky-400/[0.08] px-8 py-16 text-center">
          <Feather className="mx-auto mb-5 size-7 text-emerald-200" />
          <h2 className="mx-auto max-w-3xl font-serif text-3xl font-semibold leading-snug md:text-5xl">
            “The song that I came to sing remains unsung to this day.”
          </h2>
          <p className="mt-4 text-sm text-muted-foreground">Rabindranath Tagore, <span className="italic">Gitanjali</span></p>
          <p className="mx-auto mt-8 max-w-xl text-muted-foreground">Don't leave yours unsung.</p>
          <Button asChild size="lg" className="mt-6 rounded-full px-8">
            <Link to="/new"><PenLine /> Begin your book</Link>
          </Button>
        </motion.div>
      </section>
    </main>
  );
}
