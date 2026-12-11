const { JSDOM } = require("jsdom");
const { window } = new JSDOM("", { url: "http://localhost:3000" });

for (const key of ["window", "document", "navigator", "File", "HTMLElement"]) {
  Object.defineProperty(globalThis, key, { configurable: true, value: window[key] });
}
