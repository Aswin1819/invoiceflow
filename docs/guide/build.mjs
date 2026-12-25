// Builds docs/guide/invoiceflow-guide.pdf from guide.md + diagrams/*.mmd.
//
//   cd docs/guide && npm install && npm run build
//
// Steps:
//   1. Render every Mermaid diagram to a PNG (mermaid-cli, headless Chromium).
//   2. Convert guide.md to HTML (marked), add a cover and a table of contents.
//   3. Print to PDF with headless Chromium (puppeteer), with page numbers in the footer.
//   4. Read the PDF back (pdf.js) to find the page of each heading, write those page
//      numbers into the table of contents, and print once more.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { marked } from "marked";
import puppeteer from "puppeteer";

const DIR = path.dirname(fileURLToPath(import.meta.url));
const DIAGRAMS = path.join(DIR, "diagrams");
const OUT_PDF = path.join(DIR, "invoiceflow-guide.pdf");
const OUT_HTML = path.join(DIR, "guide.html");

// 1. Diagrams -------------------------------------------------------------
const mmdc = path.join(DIR, "node_modules", ".bin", process.platform === "win32" ? "mmdc.cmd" : "mmdc");
const mermaidConfig = path.join(DIR, "mermaid-config.json");
fs.writeFileSync(
  mermaidConfig,
  JSON.stringify({ theme: "neutral", themeVariables: { fontFamily: "Segoe UI, Helvetica, Arial, sans-serif", fontSize: "15px" } })
);
for (const f of fs.readdirSync(DIAGRAMS).filter((f) => f.endsWith(".mmd")).sort()) {
  const src = path.join(DIAGRAMS, f);
  const png = src.replace(/\.mmd$/, ".png");
  if (fs.existsSync(png) && fs.statSync(png).mtimeMs > fs.statSync(src).mtimeMs) continue;
  console.log(`diagram  ${f}`);
  execFileSync(mmdc, ["-i", src, "-o", png, "-s", "3", "-b", "white", "-c", mermaidConfig], { stdio: "inherit", shell: true });
}

// 2. HTML -------------------------------------------------------------------
const md = fs.readFileSync(path.join(DIR, "guide.md"), "utf8");
const slug = (s) => s.toLowerCase().replace(/<[^>]+>/g, "").replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "");
const headings = [];
const renderer = new marked.Renderer();
renderer.heading = function ({ tokens, depth }) {
  const text = this.parser.parseInline(tokens);
  const id = slug(text);
  if (depth <= 2) headings.push({ depth, text, id });
  return `<h${depth} id="${id}">${text}</h${depth}>\n`;
};
// Images become numbered figures with a caption taken from the alt text.
let fig = 0;
renderer.image = ({ href, text }) => {
  fig += 1;
  return `<figure><img src="${href}" alt="${text}"><figcaption>Figure ${fig}. ${text}</figcaption></figure>`;
};
const body = marked
  .parse(md, { renderer })
  // marked wraps an image in <p>; a <figure> inside <p> is invalid HTML and breaks page-break rules.
  .replace(/<p>(<figure>[\s\S]*?<\/figure>)<\/p>/g, '$1')
  // Keep a heading on the same page as a figure that directly follows it.
  // The heading pattern must not cross into a later heading, or one block would swallow pages.
  .replace(/(<h([23])[^>]*>(?:(?!<\/?h[1-6])[\s\S])*<\/h\2>)\s*(<figure>(?:(?!<\/figure>)[\s\S])*<\/figure>)/g, '<div class="keep">$1$3</div>');

function tocHtml(pages = {}) {
  const items = headings
    .map((h) => `<li class="d${h.depth}"><a href="#${h.id}"><span>${h.text}</span><span class="pg">${pages[h.id] ?? ""}</span></a></li>`)
    .join("\n");
  return `<nav class="toc"><h2 class="toc-title">Contents</h2><ul>${items}</ul></nav>`;
}

const css = fs.readFileSync(path.join(DIR, "guide.css"), "utf8");
const today = new Date().toISOString().slice(0, 10);
function page(pages) {
  return `<!doctype html><html><head><meta charset="utf-8"><title>InvoiceFlow+ learning guide</title>
<style>${css}</style></head><body>
<section class="cover">
  <div class="kicker">Forward Deployed Engineering portfolio</div>
  <h1 class="title">InvoiceFlow+</h1>
  <div class="subtitle">An end-to-end learning guide</div>
  <p class="lede">Invoice automation for finance operations: extraction with citations, calibrated
  confidence, 3-way matching, a human review queue and idempotent export, built on 100 real receipts.</p>
  <div class="meta">Generated ${today} from <code>docs/guide/guide.md</code></div>
</section>
${tocHtml(pages)}
<main>${body}</main>
</body></html>`;
}

// 3 + 4. PDF, twice ---------------------------------------------------------
// chrome-headless-shell: the lightweight headless build, reliable for printToPDF.
const browser = await puppeteer.launch({ headless: "shell" });
async function print(pages) {
  fs.writeFileSync(OUT_HTML, page(pages));
  const tab = await browser.newPage();
  await tab.goto(pathToFileURL(OUT_HTML).href, { waitUntil: "networkidle0" });
  await tab.pdf({
    path: OUT_PDF,
    format: "A4",
    printBackground: true,
    displayHeaderFooter: true,
    headerTemplate: "<span></span>",
    footerTemplate: `<div style="font-size:8px;width:100%;padding:0 18mm;color:#888;display:flex;justify-content:space-between;font-family:Segoe UI,Arial,sans-serif">
      <span>InvoiceFlow+ learning guide</span><span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>`,
    margin: { top: "18mm", bottom: "18mm", left: "18mm", right: "18mm" },
  });
  await tab.close();
}

async function headingPages() {
  const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
  const doc = await pdfjs.getDocument({ data: new Uint8Array(fs.readFileSync(OUT_PDF)) }).promise;
  const norm = (s) => s.replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").replace(/\s+/g, "");
  const texts = [];
  for (let i = 1; i <= doc.numPages; i++) {
    const c = await (await doc.getPage(i)).getTextContent();
    texts.push(norm(c.items.map((it) => it.str).join("")));
  }
  const pages = {};
  let from = 2; // skip cover; the TOC pages also contain every heading, so search after them
  const tocEnd = texts.findIndex((t, i) => i > 0 && t.includes(norm(headings[0].text)) && !t.includes("Contents"));
  from = tocEnd > 0 ? tocEnd : from;
  for (const h of headings) {
    const n = norm(h.text);
    const idx = texts.findIndex((t, i) => i >= from && t.includes(n));
    if (idx >= 0) {
      pages[h.id] = idx + 1;
      from = idx;
    }
  }
  return { pages, total: doc.numPages };
}

await print({});
const { pages } = await headingPages();
await print(pages);
const { total } = await headingPages();
await browser.close();
fs.rmSync(mermaidConfig);
console.log(`wrote ${path.relative(process.cwd(), OUT_PDF)} (${total} pages)`);
