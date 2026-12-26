/* Speech Elf — Word documents, made in the browser. A .docx file is a zip of a
   few XML files; makeZip is in app.js. */

const makeDocx = (() => {
  "use strict";
  const HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
  const W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"';
  const PKG = "http://schemas.openxmlformats.org/package/2006";
  const DOC = "http://schemas.openxmlformats.org/officeDocument/2006";
  const MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

  // XML can't hold control characters, even escaped.
  const clean = (text) => text.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\uFFFE\uFFFF]/g, "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  const para = (text, style) =>
    `<w:p>${style ? `<w:pPr><w:pStyle w:val="${style}"/></w:pPr>` : ""}` +
    `<w:r><w:t xml:space="preserve">${clean(text)}</w:t></w:r></w:p>`;
  const paras = (text) => text.split(/\r?\n/).map((line) => para(line)).join("");

  const style = (id, name, look, spacing, extra = "") =>
    `<w:style w:type="paragraph" w:styleId="${id}"><w:name w:val="${name}"/><w:basedOn w:val="Normal"/>` +
    `<w:next w:val="Normal"/><w:qFormat/><w:pPr>${spacing}${extra}</w:pPr><w:rPr>${look}</w:rPr></w:style>`;

  // Tamil takes the "cs" font and sizes. Nirmala UI comes with Windows.
  const STYLES = HEAD + `<w:styles ${W}><w:docDefaults><w:rPrDefault><w:rPr>` +
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Nirmala UI"/>' +
    '<w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="en-IN" w:bidi="ta-IN"/></w:rPr></w:rPrDefault>' +
    '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="300" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>' +
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>' +
    style("Heading1", "heading 1", '<w:b/><w:bCs/><w:sz w:val="32"/><w:szCs w:val="32"/>',
      '<w:keepNext/><w:spacing w:before="360" w:after="60"/>', '<w:outlineLvl w:val="0"/>') +
    style("Heading2", "heading 2", '<w:b/><w:bCs/><w:sz w:val="26"/><w:szCs w:val="26"/>',
      '<w:keepNext/><w:spacing w:before="240" w:after="60"/>', '<w:outlineLvl w:val="1"/>') +
    style("About", "About", '<w:color w:val="595959"/><w:sz w:val="20"/><w:szCs w:val="20"/>',
      '<w:spacing w:after="160"/>') +
    "</w:styles>";

  /* items: [{ title, about, text, tanglish }] */
  return (items) => {
    const body = items.map((t) =>
      para(t.title, "Heading1") + (t.about ? para(t.about, "About") : "") + paras(t.text) +
      (t.tanglish ? para("Tanglish", "Heading2") + paras(t.tanglish) : "")).join("");
    const zip = makeZip([
      { name: "[Content_Types].xml", text: HEAD + `<Types xmlns="${PKG}/content-types">` +
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
        `<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>` +
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>' },
      { name: "_rels/.rels", text: HEAD + `<Relationships xmlns="${PKG}/relationships">` +
        `<Relationship Id="rId1" Type="${DOC}/relationships/officeDocument" Target="word/document.xml"/></Relationships>` },
      { name: "word/_rels/document.xml.rels", text: HEAD + `<Relationships xmlns="${PKG}/relationships">` +
        `<Relationship Id="rId1" Type="${DOC}/relationships/styles" Target="styles.xml"/></Relationships>` },
      { name: "word/styles.xml", text: STYLES },
      { name: "word/document.xml", text: HEAD + `<w:document ${W}><w:body>${body}<w:sectPr>` +
        '<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" ' +
        'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>' },
    ]);
    return new Blob([zip], { type: MIME });
  };
})();
