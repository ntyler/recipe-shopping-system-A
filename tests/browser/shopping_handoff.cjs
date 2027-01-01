const {chromium}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const base=process.argv[2], fs=require('fs'), path=require('path');
const config=JSON.parse(fs.readFileSync(0,'utf8'));
const errors=[], visits=[];
(async()=>{
    const browser=await chromium.launch({channel:'chrome',headless:true});
    const context=await browser.newContext({viewport:{width:1600,height:980},colorScheme:'dark'});
    await context.addCookies([config.cookie]);
    const mom=await context.newPage(),dad=await browser.newPage({viewport:{width:390,height:844}});
    // Small synthetic labels for photo upload and thumbnail assertions. No external image requests.
    const photo=async lime=>({
        name:'label.jpg', mimeType:'image/jpeg',
        buffer:Buffer.from(await dad.evaluate(isLime=>{
            const canvas=document.createElement('canvas'), ctx=canvas.getContext('2d');
            canvas.width=canvas.height=360;
            const color=isLime?'#174d22':'#772837';
            const bg=ctx.createLinearGradient(0,0,360,0);
            for(const [pos,tint] of [[0,color],[0.17,'#faf1d4'],[0.75,'#fff8d8'],[1,color]]) bg.addColorStop(pos,tint);
            ctx.fillStyle=bg;ctx.fillRect(0,0,360,360);
            ctx.textAlign='center';ctx.fillStyle=color;
            ctx.fillRect(0,0,360,27);ctx.fillRect(0,333,360,27);
            ctx.font='bold 19px Arial';ctx.fillText('SAMPLE LABEL',180,63);
            ctx.font='bold 55px Georgia';
            ctx.fillText(isLime?'Lime':'Red Wine',180,126);
            ctx.fillText(isLime?'Juice':'Vinegar',180,181);
            ctx.lineWidth=3;ctx.strokeStyle=color;
            ctx.beginPath();ctx.arc(180,239,39,0,2*Math.PI);ctx.stroke();
            for(let i=0;i<8;i++){
                ctx.beginPath();ctx.moveTo(180,239);
                ctx.lineTo(180+35*Math.sin(i*Math.PI/4),239+35*Math.cos(i*Math.PI/4));ctx.stroke();
            }
            ctx.font='bold 21px Arial';ctx.fillText(isLime?'4 FL OZ':'Organic vinegar',180,310);
            return canvas.toDataURL('image/jpeg').split(',')[1];
        },lime),'base64')
    });
    const snap=async(page,name)=>{
        if(config.shots) await page.screenshot({path:path.join(config.shots,name+'.png'),timeout:65000});
        if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) errors.push('overflow on '+name);
        visits.push(name);
    };
    for(const page of [mom,dad]){
        page.setDefaultTimeout(42000);
        page.on('pageerror',e=>errors.push(e.message));
        page.on('console',m=>{if(['error','warning'].includes(m.type())) errors.push(m.text().slice(0,200));});
        page.on('response',r=>{if(r.status()>=400) errors.push(r.status()+' '+r.url().split('?')[0]);});
    }
    const click=(page,name)=>page.locator('[data-ho="'+name+'"]:visible').first().click();
    try{
        await mom.goto(base+'/shopping-lists',{waitUntil:'domcontentloaded',timeout:90000});
        await mom.locator('#shoppingListsPage .ho-send').waitFor();
        await mom.waitForTimeout(800);
        await snap(mom,'owner-list');
        await mom.setViewportSize({width:390,height:844});
        await snap(mom,'owner-mobile');
        await mom.setViewportSize({width:320,height:780});
        await snap(mom,'owner-narrow');
        await mom.setViewportSize({width:1600,height:980});
        await mom.locator('#shoppingListsPage .ho-send').click();
        await mom.locator('.ho-dialog [name=shopper]').fill('Dad');
        await mom.locator('.ho-dialog [name=phone]').fill('(202) 555-0146');
        if(config.mockVision) await mom.locator('.ho-dialog [name=ai]').check();
        await mom.locator('.ho-dialog [data-ho=create-sms]').waitFor();
        await snap(mom,'owner-send');
        await click(mom,'create-copy');
        const url=await mom.locator('.ho-dialog [name=url]').inputValue();
        if(!url.startsWith('https://pantry.example/shop-trip#')) throw Error('Wrong shopper base');
        if(!decodeURIComponent(await mom.locator('.ho-dialog a[href^="sms:"]').getAttribute('href')).includes(url))
            throw Error('Missing SMS link');
        await click(mom,'close');
        await dad.goto(base+'/shop-trip'+new URL(url).hash,{waitUntil:'domcontentloaded'});
        await dad.getByText('0 of 8 in cart').waitFor();
        const tick=name=>dad.getByRole('checkbox',{name,exact:true}).click();
        await tick('Lemons');
        await dad.getByText('1 of 8 in cart').waitFor();
        await tick('Onions');
        await dad.getByText('2 of 8 in cart').waitFor();
        await snap(dad,'dad-list');
        await mom.getByText('2 of 8 in cart').waitFor();
        await dad.getByRole('button',{name:'Scan Red wine vinegar'}).click();
        await snap(dad,'dad-scan');
        if(config.mockVision) await dad.locator('dialog summary').filter({hasText:'Review manually'}).click();
        async function checkLabel(text){
            await dad.locator('[name=ingredients]').fill(text);
            await dad.locator('[name=complete]').check();
            await click(dad,'manual');
        }
        await checkLabel('Vinegar, citric acid');
        await dad.locator('dialog .conflict').waitFor();
        await click(dad,'again');
        if(config.mockVision){
            await dad.locator('[name=upload]').setInputFiles(await photo(false));
            await dad.locator('[name=consent]').check();
            await click(dad,'read');
        }else await checkLabel('Organic vinegar');
        await dad.locator('dialog .match').waitFor();
        await click(dad,'checked');
        await dad.getByText('3 of 8 in cart').waitFor();
        await dad.getByRole('button',{name:'Options for Limes'}).click();
        await click(dad,'replace');
        await dad.locator('[name=product]').fill('Lime juice');
        await dad.locator('[name=amount]').fill('4');
        await dad.locator('[name=unit]').fill('fl oz');
        await dad.locator('[name=note]').fill('Out of limes. Is bottled juice OK?');
        await dad.locator('[data-replacement-photo]').setInputFiles(await photo(true));
        await click(dad,'ask');
        await mom.locator('#ho-live [data-ho=review-swap]').first().waitFor();
        await mom.locator('#ho-live .ho-proposal img[src]').first().evaluate(img=>img.decode());
        await snap(mom,'owner-live');
        await mom.setViewportSize({width:390,height:844});
        await click(mom,'activity');
        await mom.locator('#ho-live .ho-proposal img[src]').first().evaluate(img=>img.decode());
        await snap(mom,'owner-activity');
        await click(mom,'review-swap');
        await mom.locator('.ho-dialog img[src]').first().evaluate(img => img.decode());
        await snap(mom,'owner-swap');
        await click(mom,'approve');
        await dad.getByText('Approved · Waiting for checkoff').waitFor();
        await tick('Lime juice');
        await mom.getByText('4 of 8 in cart').waitFor();
        await click(mom,'chat');
        await mom.locator('[name=chat]').fill('Thanks!');
        await click(mom,'say'); await mom.locator('.ho-thread p').filter({hasText:'Thanks!'}).waitFor();
        await click(mom,'close');
        await dad.getByText('Message sender (1)').waitFor();
        await click(dad,'chat'); await dad.locator('.ho-thread p').filter({hasText:'Thanks!'}).waitFor(); await click(dad,'close');
        await click(dad,'finish');await click(dad,'done');
        await dad.getByText('Shopping complete').waitFor();
        await mom.locator('#ho-live [data-ho=review]').waitFor();
        await click(mom,'review');
        for(const input of await mom.locator('.ho-buy [name=amount]').all()) if(!await input.inputValue()) await input.fill('2');
        await snap(mom,'owner-review');
        await click(mom,'confirm');
        await mom.getByText('Purchases added to pantry').waitFor();
        console.log(JSON.stringify({visits,errors,titles:[await mom.title(),await dad.title()]}));
    }catch(e){
        for(const [page,name] of [[mom,'mom-error'],[dad,'dad-error']]){
            await snap(page,name).catch(()=>{});
            console.error(name,await page.locator('body').innerText().then(t=>t.slice(-800)).catch(()=>''));
        }
        console.error(JSON.stringify({visits,errors:errors.slice(-8)})); throw e;
    }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
