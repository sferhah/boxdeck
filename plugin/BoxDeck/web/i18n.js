// The pages' language: the one chosen in the menu (kept in this browser), else the browser's, else English.
// The English text is the key; a text without a translation stays in English. Texts: lang/*.json (tools/i18n.py).
//   T`Remove ${n} channels`   a text of the scripts: the key is "Remove {0} channels"
//   tr(message)               what the receiver answered, recognised by its wording
//   translatePage()           the texts written in the page; an element with data-t is one text, tags included
// The languages are the files of lang/, each with its own name: the script lang/list, loaded before this one, gives them.
const LANGS = { en: 'English', ...window.LANG_NAMES };
const LANG = (() => {
  let chosen = null;
  try { chosen = localStorage.getItem('boxdeck.lang'); } catch (e) {}
  const wanted = [chosen, ...(navigator.languages || [navigator.language])].filter(Boolean).map(l => l.toLowerCase().split('-')[0]);
  return wanted.find(l => Object.hasOwn(LANGS, l)) || 'en';
})();
const RTL = ['ar', 'fa', 'he', 'ur'].includes(LANG);
// How dates and numbers are written: the browser's own culture of that language if it has one (es-MX), else the
// language's. Arabic and Persian with 24 hours and the digits 0-9; the second is for a language the browser doesn't know.
const LOCALE = (() => {
  const own = (navigator.languages || [navigator.language]).filter(l => l && l.toLowerCase().split('-')[0] === LANG);
  const culture = (own.find(l => l.includes('-')) || (LANG === 'en' ? 'en-GB' : LANG)).split('-u-')[0];
  return [LANG === 'ar' || LANG === 'fa' ? culture + '-u-hc-h23-nu-latn' : culture, LANG === 'kab' ? 'fr' : 'en-GB'];
})();
const fmtNumber = (n, digits, options) => new Intl.NumberFormat(LOCALE, { minimumFractionDigits: digits, maximumFractionDigits: digits, ...options }).format(n);
let TEXTS = { page: {}, box: {} };
document.documentElement.lang = LANG;
document.documentElement.dir = RTL ? 'rtl' : 'ltr';
if (LANG !== 'en') document.write(`<script src="lang/${LANG}"><\/script>`);  // sets TEXTS, before the page is drawn

// A name in Latin letters inside a right-to-left text: kept in its own order ("7,0W - Fav" would show as "W - Fav 7,0")
const isolate = s => RTL && /[A-Za-z]/.test(s) ? '\u2068' + s + '\u2069' : s;
const fillIn = (text, values) => text.replace(/\{(\d+)\}/g, (m, i) => i in values ? isolate(values[i]) : m);
// Spaces around a text are kept, those inside count as one
function lookUp(texts, text) {
  const [, before, key, after] = /^(\s*)([^]*?)(\s*)$/.exec(text), found = texts[key.replace(/\s+/g, ' ')];
  return found ? before + found + after : null;
}
function T(parts, ...values) {
  const key = parts.reduce((s, p, i) => s + '{' + (i - 1) + '}' + p);
  return fillIn(lookUp(TEXTS.page, key) || key, values);
}
let patterns = null;
function tr(message, depth = 0) {
  if (typeof message !== 'string' || LANG === 'en' || depth > 3) return message;
  const text = message.replace(/^(["'])([^]*)\1$/, '$2');  // a Python KeyError quotes its text
  const same = lookUp(TEXTS.box, text);
  if (same) return same;
  // the most precise wording first; what stands for a value may be a text too
  patterns ??= Object.keys(TEXTS.box).filter(k => TEXTS.box[k] && /\{\d+\}/.test(k)).sort((a, b) => b.replace(/\{\d+\}/g, '').length - a.replace(/\{\d+\}/g, '').length)
    .map(k => [new RegExp('^' + k.split(/\{\d+\}/).map(s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/ /g, '\\s+')).join('([^]*?)') + '$', 'i'), k]);
  const [, before, body, after] = /^(\s*)([^]*?)(\s*)$/.exec(text);
  for (const [re, key] of patterns) {
    const m = re.exec(body);
    // an amount ("{0} MB") is written the language's way; a version ("9.2") isn't one
    const amount = (v, i) => /^\d+\.\d+$/.test(v) && new RegExp(`\\{${i}\\} ?(MB|%)`).test(key) ? fmtNumber(+v, v.split('.')[1].length) : tr(v, depth + 1);
    if (m) return before + fillIn(TEXTS.box[key], m.slice(1).map(amount)) + after;
  }
  if (depth && body.includes(', ')) return before + body.split(', ').map(v => tr(v, depth + 1)).join(LANG === 'ar' || LANG === 'fa' ? '، ' : ', ') + after;
  return message;
}
function translatePage() {
  if (LANG === 'en') return;
  const texts = TEXTS.page;
  for (const e of document.querySelectorAll('[placeholder], [title], [aria-label], [alt]'))
    for (const a of ['placeholder', 'title', 'aria-label', 'alt']) { const t = e.hasAttribute(a) && lookUp(texts, e.getAttribute(a)); if (t) e.setAttribute(a, t); }
  for (const e of document.querySelectorAll('[data-t]')) { const t = lookUp(texts, e.innerHTML); if (t) e.innerHTML = t; }
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, n => n.parentElement.closest('script, style, code, pre, [data-t]') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT);
  while (walk.nextNode()) { const t = lookUp(texts, walk.currentNode.data); if (t) walk.currentNode.data = t; }
}
function chooseLanguage(lang) {
  try { localStorage.setItem('boxdeck.lang', lang); } catch (e) {}
  location.reload();
}
