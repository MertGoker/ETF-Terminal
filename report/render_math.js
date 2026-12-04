// Pre-render every $$...$$ (display) and \(...\) (inline) formula in an HTML
// file with KaTeX, so the PDF needs no JavaScript or network at print time.
//   npm install katex@0.16.11
//   node report/render_math.js in.html out.html
const fs = require("fs");
const katex = require("katex");
const [, , src, dst] = process.argv;
let html = fs.readFileSync(src, "utf8");
const opts = (display) => ({ displayMode: display, throwOnError: true, strict: "ignore",
                             macros: { "\\R": "\\mathbb{R}" } });
html = html.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => katex.renderToString(tex, opts(true)));
html = html.replace(/\\\(([\s\S]+?)\\\)/g, (_, tex) => katex.renderToString(tex, opts(false)));
fs.writeFileSync(dst, html);
console.log("math rendered ->", dst);
