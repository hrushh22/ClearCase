// Browser check of the published demo, in a fresh profile: the static demo (recorded case, no server) and, with
// --live, the switch to a public-demo server. Uses an installed Chrome through playwright-core (CHROME_PATH).
//
//   node e2e/demo.mjs http://127.0.0.1:8080/ClearCase/ [--live] [--out shots/] [--voice question.wav]
//
// --voice plays a WAV file of "What is the insurance claim number?" into a fake microphone, to check speech to text in
// the browser (the Whisper model is downloaded from the Hugging Face Hub on first use).
// Exits 1 on any failed step or browser error. CI runs it on every push (.github/workflows/ci.yml).
import { chromium } from "playwright-core";
import { mkdirSync } from "node:fs";

const args = process.argv.slice(2);
const BASE = args.find((a) => a.startsWith("http"));
const LIVE = args.includes("--live");
const opt = (name, dflt) => (args.includes(name) ? args[args.indexOf(name) + 1] : dflt);
const OUT = opt("--out", "e2e-shots");
const VOICE = opt("--voice", null);
const CHROME = process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({ executablePath: CHROME, headless: true,
  args: VOICE ? ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", `--use-file-for-fake-audio-capture=${VOICE}%noloop`] : [] });
const page = await (await browser.newContext({ viewport: { width: 1400, height: 950 } })).newPage();
const problems = [];
let failed = 0;
let current = "opening";  // the step running, for error reports
page.on("pageerror", (e) => problems.push(`${current}: page error: ${e.message.slice(0, 200)}`));
page.on("console", (m) => {
  // without --live there is no server: the static demo's wake-up ping is expected to fail
  if (m.type() === "error" && (LIVE || !/ERR_CONNECTION_REFUSED|Failed to fetch/.test(m.text()))) problems.push(`${current}: console: ${m.text().slice(0, 200)}`);
});
page.on("response", (r) => { if (r.status() >= 400 && !r.url().includes("/api/")) problems.push(`${current}: ${r.status()} ${r.url()}`); });
const inflight = new Set();  // API requests not yet answered
const isApi = (r) => r.url().includes("/api/");
page.on("request", (r) => isApi(r) && inflight.add(r));
page.on("requestfinished", (r) => inflight.delete(r));
page.on("requestfailed", (r) => inflight.delete(r));

// on GitHub Actions, failures also become annotations on the run page
const annotate = (msg) => process.env.GITHUB_ACTIONS && console.log(`::error title=Browser check::${msg.replace(/%/g, "%25").replace(/\r?\n/g, " ")}`);

async function step(name, fn) {
  current = name;
  const t = Date.now();
  try {
    await fn();
    console.log(`ok    ${name} (${Date.now() - t} ms)`);
  } catch (e) {
    failed++;
    const why = String(e.message).split("\n")[0];
    console.log(`FAIL  ${name}: ${why}`);
    annotate(`${name}: ${why}`);
    await page.getByLabel("Close").click({ timeout: 1000 }).catch(() => {});  // so one failure doesn't fail the next step
    await page.screenshot({ path: `${OUT}/fail-${name.replace(/\W+/g, "-")}.png` }).catch(() => {});
  }
}
const dialog = () => page.getByRole("dialog");

/** Waits until `ok()` is true (slow CI machines), else fails with `what`. */
async function until(ok, what, ms = 8000) {
  for (const end = Date.now() + ms; Date.now() < end; await page.waitForTimeout(150)) if (await ok()) return;
  throw new Error(what);
}
/** Waits until the page has had no API request in flight for half a second (a free host can be slow). */
async function settled() {
  let quietSince = 0;
  const waiting = () => [...inflight].map((r) => `${r.method()} ${new URL(r.url()).pathname}`).join(", ");
  await until(async () => (inflight.size ? (quietSince = 0) : (quietSince ||= Date.now())) && Date.now() - quietSince >= 500,
    "API requests still running", 45000).catch(() => { throw new Error(`API requests still running: ${waiting()}`); });
}

const openAssistant = async () => { if (!(await dialog().count())) await page.getByLabel("Open the case assistant").click(); };
/** Answers with a source, whoever wrote them: an AI model shows its sources as chips, not [1] in the text. */
const cited = () => dialog().locator("button.cite");

/** Speaks the --voice file into the assistant and waits for the transcript and the answer (`answer` text, or a new
 * cited answer when null). */
async function voiceQuestion(answer) {
  await openAssistant();
  const asked = dialog().locator(".justify-end");  // the visitor's messages
  const replies = answer ? dialog().getByText(answer) : cited();
  const [n, r] = [await asked.count(), await replies.count()];
  const t = Date.now();
  await page.getByLabel("Speak your question").click();
  await page.waitForTimeout(4000);
  await page.getByLabel("Stop recording").click();
  await asked.nth(n).waitFor({ timeout: 180000 });
  const text = await asked.nth(n).innerText();
  console.log(`      heard "${text}" (${Date.now() - t} ms from the start of recording)`);
  if (!/insurance|claim|number/i.test(text)) throw new Error(`unexpected transcript: ${text}`);
  await replies.nth(r).waitFor({ timeout: 30000 });
  await page.getByLabel("Close").click();
}

const t0 = Date.now();
await page.goto(BASE);
await step("the static demo opens on the recorded case", async () => {
  await page.getByText("Case digest").first().waitFor({ timeout: 15000 });
  await page.getByText(/Static demo|Go live/).first().waitFor();
  console.log(`      first view ${Date.now() - t0} ms`);
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/dashboard.png` });
});
await step("chat answers a suggested question and any other one, with sources", async () => {
  await page.getByLabel("Open the case assistant").click();
  await page.getByRole("button", { name: "What's the Medicaid lien?" }).click();
  await dialog().getByText(/static demo, so no AI model/).first().waitFor({ timeout: 8000 });
  await page.getByPlaceholder("Ask about this case…").fill("What is the insurance claim number?");
  await page.getByLabel("Send").click();
  await dialog().getByText(/static demo, so no AI model/).nth(1).waitFor({ timeout: 8000 });
  await dialog().locator("button.cite").last().click();
  await page.getByText(/Opened from Clio record/i).first().waitFor({ timeout: 8000 });
  await page.keyboard.press("Escape");
  await page.getByLabel("Close").click();
});
if (VOICE) await step("a spoken question is transcribed in the browser and answered", () => voiceQuestion(/static demo, so no AI model/));
await step("the waterfall recomputes in the browser; saving needs the live server", async () => {
  await page.getByRole("tab", { name: /money/i }).click();
  const net = () => page.getByText("Client net").first().locator("xpath=..").innerText();
  await until(async () => /\$\d/.test(await net()), "no client net shown");
  const before = await net();
  await page.locator('input[type="range"]').first().fill("150000");
  await until(async () => (await net()) !== before, "client net did not change");
  await page.getByRole("button", { name: "Save scenario" }).click();
  await page.getByText(/needs the live server/).waitFor({ timeout: 4000 });
});
await step("a scanned PDF opens at the cited page", async () => {
  await page.getByRole("button", { name: "Dig deep" }).click();
  await page.getByRole("button", { name: /Open source: Document/ }).first().click();
  await page.locator("canvas").first().waitFor({ timeout: 20000 });
  await page.getByText(/Highlighted on page \d+/).waitFor({ timeout: 20000 });
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${OUT}/pdf.png` });
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "2-minute brief" }).click();
});
await step("X-Ray time travel shows the file as of an earlier day", async () => {
  await page.goto(BASE + "#/xray");
  await page.getByText("Case Constellation").waitFor({ timeout: 10000 });
  const slider = page.getByLabel("Show the file as of a date");
  await slider.fill(String(Number(await slider.getAttribute("min")) + 60));
  await page.getByText(/What the file showed as of/).waitFor({ timeout: 8000 });
  await page.screenshot({ path: `${OUT}/xray.png` });
});
await step("the recorded provider link verifies every signature in the browser", async () => {
  const m = await (await fetch(new URL("demo/manifest.json", BASE))).json();
  await page.goto(BASE + "#/p/" + m.provider_token);
  await page.getByText(/Every item below was checked in your browser/).waitFor({ timeout: 10000 });
});

if (LIVE) {
  await page.goto(BASE + "#/");
  await step("once the live server answers, Go live signs in as the demo attorney", async () => {
    await page.getByRole("button", { name: "Go live" }).click({ timeout: 30000 });
    await page.getByRole("button", { name: /Sync/ }).waitFor({ timeout: 15000 });
    await settled();  // the server's status has arrived
    if (await page.getByRole("button", { name: /Rebuild/ }).count()) throw new Error("Rebuild offered on the public demo");
  });
  await step("live: chat and a signed share link come from the server", async () => {
    await openAssistant();
    const before = await cited().count();
    await page.getByPlaceholder("Ask about this case…").fill("What is the insurance claim number?");
    await page.getByLabel("Send").click();
    await cited().nth(before).waitFor({ timeout: 30000 });
    await page.getByLabel("Close").click();
    await page.goto(BASE + "#/share");
    await page.getByRole("button", { name: /Sign and create link/ }).click();
    await page.getByText(/Link ready/).waitFor({ timeout: 10000 });
  });
  if (VOICE) await step("live: a spoken question is transcribed (by the server's model, or in the browser) and answered", () => voiceQuestion(null));
  await step("signed out, the sign-in screen offers the demo in one click", async () => {
    await page.goto(BASE + "#/");
    await page.getByText("Case digest").first().waitFor({ timeout: 15000 });
    await settled();  // a request still loading when the session ends would rightly get 401
    await page.getByRole("button", { name: /Sign out/ }).click();
    await page.getByRole("button", { name: /Open the demo case/ }).click();
    await page.getByText("Case digest").first().waitFor({ timeout: 15000 });
  });
  await step("Static goes back to the recording", async () => {
    await page.getByRole("button", { name: /Static/ }).click();
    await page.getByText(/Static demo|Go live/).first().waitFor({ timeout: 15000 });
  });
}

await browser.close();
for (const p of new Set(problems)) { console.log(`ERROR ${p}`); annotate(p); }
console.log(failed || problems.length ? `${failed} failed step(s), ${problems.length} browser error(s)` : "all steps passed, no browser errors");
process.exit(failed || problems.length ? 1 : 0);
