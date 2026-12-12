"""R534 — a line breaks between words, or between the parts of what holds no space.

A recorded error was cut anywhere (« libr / ary.db »), and a setting's key or
value was cut inside a word or a number (« errors_threshol / d »,
« 108 / 0 ») although the row had places to break. Read here character by
character, where each line really ends, on a phone and on a desktop:

1. a failed run's recorded error is cut at a space; only a word longer than the
   line — a path — breaks inside;
2. a setting's key is cut after « . » or « _ »;
3. a setting's value with no space is cut between its parts, never inside a
   word or a number.

Red before the fix: the error drawn `break-all`, the key and the value broken
anywhere.
"""
import asyncio

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright

KEY = "trailers.circuit_breakers.youtube.errors_threshold"
VALUE_KEY = "trailers.ytdlp.format"
VALUE = "bestvideo[height<=1080]+bestaudio/best[height<=1080]"

# Two rows the seed does not hold, put first in the rubric the state opens.
HOLD_THEM = """([key, valueKey, value]) => {
  const address = ['/api/v1/config/schema'];
  const topics = window.__queries.getQueryData(address);
  window.__queries.setQueryData(address, topics.map((topic) => topic.id !== 'acquisition' ? topic : {...topic,
    settings: [{file: 'trailers', key, type: 'number', raw: 5},
               {file: 'trailers', key: valueKey, type: 'text', raw: value}, ...topic.settings]}));
}"""

# Every place a line ends between two characters that are not spaces, with the word it cut.
CUTS = """(selector) => {
  const element = document.querySelector(selector);
  if (!element) return null;
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  const characters = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    for (let index = 0; index < node.length; index += 1) {
      const range = document.createRange();
      range.setStart(node, index);
      range.setEnd(node, index + 1);
      const rect = [...range.getClientRects()].pop();
      characters.push({is: node.data[index], top: rect?.top ?? null, width: rect?.width ?? 0});
    }
  }
  const text = characters.map((one) => one.is).join('');
  const cuts = [];
  for (let index = 1; index < characters.length; index += 1) {
    const [before, after] = [characters[index - 1], characters[index]];
    if (/\\s/.test(before.is) || /\\s/.test(after.is) || before.top === null || after.top === null) continue;
    if (after.top - before.top <= 2) continue;
    let start = index;
    while (start > 0 && !/\\s/.test(text[start - 1])) start -= 1;
    const word = text.slice(start).split(/\\s/)[0];
    const wide = characters.slice(start, start + word.length).reduce((sum, one) => sum + one.width, 0);
    cuts.push({before: before.is, after: after.is, word, longer: wide > element.clientWidth + 1,
               at: text.slice(Math.max(0, index - 8), index) + ' | ' + text.slice(index, index + 8)});
  }
  return {text, cuts};
}"""


async def held(page, state):
    """Asks for a named state and lets it settle."""
    await page.evaluate("(state)=>window.__go(state)", state)
    await page.wait_for_timeout(SETTLED)


async def read_both(page, journal, width):
    """Reads the error, then the two settings rows, at one width."""
    await held(page, "run-detail-failed")
    error = await page.evaluate(CUTS, '[data-part="run/error"]')
    inside = [one["at"] for one in (error or {}).get("cuts", [])
              if not one["longer"] and one["before"] not in "-/"]
    journal.check(f"{width}: the recorded error is cut between words, a word longer than the line apart",
                  bool(error and error["text"]) and not inside, f"cut inside: {inside}")

    await held(page, "settings-topic")
    await page.evaluate(HOLD_THEM, [KEY, VALUE_KEY, VALUE])
    await page.wait_for_timeout(SETTLED)
    for name, selector, whole, allowed in (
        ("key", f'[data-setting="trailers:{KEY}"] [data-part="setting/origin"]', KEY,
         lambda one: one["before"] in "._"),
        ("value", f'[data-setting="trailers:{VALUE_KEY}"] [data-part="setting/value"]', VALUE,
         lambda one: one["before"] in "+/_=" or one["after"] == "["),
    ):
        drawn = await page.evaluate(CUTS, selector)
        wrong = [one["at"] for one in (drawn or {}).get("cuts", []) if not allowed(one)]
        journal.check(f"{width}: a setting's {name} is cut between its parts",
                      bool(drawn) and whole in drawn["text"] and not wrong,
                      f"cut inside: {wrong}" if drawn else "no such row")


async def main():
    """Reads the three texts on a phone and on a desktop."""
    journal = Journal("R534 — a line breaks between words, or between the parts of what holds no space")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors: list[str] = []
        for width, opening in (("phone", open_page), ("desktop", open_desktop)):
            context, page = await opening(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await read_both(page, journal, width)
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
