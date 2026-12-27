// Every card of All panels → Settings is drawn in WebKit, not only laid out. Home Assistant puts an opaque backdrop at
// z-index -1 behind the page, and WebKit paints positioned boxes in the later columns of a CSS column wall below it when
// no stacking context lies between the two. card-column-alignment.mjs positions whole cards, so whole cards went missing.
// Their boxes stay right, so this compares pixels: a drawn card changes the picture when it is hidden. Run against the
// built sidebar:
//   node tests/browser/settings-cards-painted.mjs   (PLAYWRIGHT_MODULE and BUNDLE as in the checks beside it)
import { createRequire } from 'node:module';
import { TABS, server } from './sidebar-fixture.mjs';

const { webkit } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const [, ready] = TABS.find(([tab]) => tab === 'settings');
// Home Assistant's partial-panel-resolver::before.
const BACKDROP = 'body::before{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;background:#fafafa}';
const settings = "document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#all-settings-cards')";

let failures = 0;
const browser = await webkit.launch();
try {
  // Two and three columns, tall enough that every card is on screen.
  for (const width of [1024, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 3200 } });
    await page.goto(`http://127.0.0.1:${server.address().port}/?tab=settings`);
    await page.addStyleTag({ content: BACKDROP });
    await page.waitForFunction(ready, null, { timeout: 15000 });
    // Only a card the column alignment moved goes missing whole, so without one this check would prove nothing.
    await page.waitForFunction(`[...${settings}.children].some(card => card.style.position === 'relative')`, null, { timeout: 15000 });
    // The alignment runs once more 120 ms after its first pass.
    await page.waitForTimeout(300);
    const cards = await page.evaluate(`[...${settings}.children].filter(card => card.matches('.card') && card.checkVisibility()).map(card => {
      const { x, y, width, height } = card.getBoundingClientRect();
      return { id: card.id, clip: { x, y, width, height } };
    })`);
    const pictures = async () => {
      const shots = [];
      for (const { clip } of cards) shots.push(await page.screenshot({ clip, animations: 'disabled' }));
      return shots;
    };
    const shown = await pictures();
    await page.evaluate(`${settings}.style.visibility = 'hidden'`);
    const hidden = await pictures();
    const blank = cards.filter((_, i) => shown[i].equals(hidden[i])).map(card => card.id);
    if (blank.length) { failures++; console.log(`not ok - ${width}px: laid out but not drawn: ${blank.join(', ')}`); }
    else console.log(`ok - ${width}px: all ${cards.length} cards are drawn`);
    await page.close();
  }
} finally { await browser.close(); server.close(); }
process.exitCode = failures ? 1 : 0;
