const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
(async () => {
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    for (const [name,width,height] of [["desktop",1440,980],["mobile",390,844]]) {
      const page = await browser.newPage({viewport:{width,height},isMobile:name==="mobile"});
      const errors=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.setDefaultTimeout(7000);
      await page.goto("http://127.0.0.1:"+process.env.CLAIMCHECK_TRIAL_PORT);
      await page.locator("#state").filter({hasText:"Revise"}).waitFor();
      const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),name+" overflow");
      await fits();
      await page.screenshot({path:"documents/"+name+".png",fullPage:true});
      await page.click("#custom");
      await page.fill("#referenceText","Studio access costs $28.");
      await page.fill("#draftText","Studio access costs $28.");
      await fits();
      await page.click("#applyPolicy");
      await page.locator("#state").filter({hasText:"Checked"}).waitFor();
      await fits();
      assert.deepEqual(errors,[]);
      await page.close();
      console.log("PASS",name);
    }
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
