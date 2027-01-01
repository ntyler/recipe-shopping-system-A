// Derived only from the signed-in shopper's purchase snapshots, on the history page.
window.PurchaseInsights = (()=>{
    'use strict';

    const clean=value=>String(value??'').normalize('NFKC').trim().toLowerCase().replace(/\s+/g,' ');
    const storeName=line=>line.store || line.group.store || 'Store not recorded';
    const dateOf=line=>line.group.kind==='receipt'?line.group.purchase_date:line.group.date;
    function productKey(line) {
        // Receipt line IDs and trip package IDs are not stable product identifiers.
        const code=clean(line.code);
        const id=code?['code',code]:[clean(line.name),clean(line.brand),clean(line.variant)];
        return JSON.stringify([...id,clean(line.size || line.package_size)]);
    }
    function amount(value) {
        const text=clean(value);
        if (!/^(?:\d+\.?\d*|\.\d+)$/.test(text)) return null;
        const n=Number(text);
        return Number.isFinite(n) ? n : null;
    }
    function quantity(value) {
        const fraction=clean(value).match(/^(?:(\d+)\s+)?(\d+)\/([1-9]\d*)$/);
        return fraction ? Number(fraction[1]||0)+Number(fraction[2])/Number(fraction[3]) : amount(value);
    }
    function observation(line) {
        // purchase_price is the whole receipt line. Never substitute the current catalog offer.
        const paid=amount(line.purchase_price);
        const qty=quantity(line.quantity);
        const raw=clean(line.unit);
        const unit=!raw || /^(?:each|ea|units?|pcs?|pieces?|ct|count)$/.test(raw) ? 'item' : clean(line.measure) || raw;
        const currency=clean(line.currency || line.group.currency).toUpperCase();
        const date=dateOf(line);
        return {line,paid,qty,unit,currency,date,perUnit:qty>0 && paid!=null?paid/qty:null};
    }
    function products(input) {
        const byProduct=new Map(), seen=new Set();
        // The same line can be present in both a receipt snapshot and a pantry purchase event.
        const ordered=input.slice().sort((a,b)=>Number(b.group.kind==='receipt')-Number(a.group.kind==='receipt'));
        for (const line of ordered) {
            const source=line.source_receipt_id;
            const key=line.receipt_line_key || line.id;
            if (source && key) {
                const id=JSON.stringify([source,key]);
                if (seen.has(id)) continue;
                seen.add(id);
            }
            const id=productKey(line);
            if (!byProduct.has(id)) byProduct.set(id,{id,rows:[],trips:new Set(),series:new Map()});
            const product=byProduct.get(id);
            product.trips.add(source?'receipt:'+source:line.group.group);
            product.rows.push(observation(line));
        }
        const results=[...byProduct.values()];
        for (const product of results) {
            product.rows.sort((a,b)=>(b.date||'').localeCompare(a.date||''));
            product.latest=product.rows[0].line;
            product.photo=product.rows.find(r=>r.line.thumbnail || r.line.offer?.photos?.Front)?.line || product.latest;
            product.count=product.trips.size;
            product.priced=product.rows.filter(r=>r.paid!=null);
            for (const row of product.priced) {
                if (row.perUnit==null || !row.date || !Number.isFinite(Date.parse(row.date))) continue;
                const key=JSON.stringify([row.currency,row.unit]);
                if (!product.series.has(key)) product.series.set(key,{unit:row.unit,currency:row.currency,days:new Map()});
                const {days}=product.series.get(key);
                if (!days.has(row.date)) days.set(row.date,{date:row.date,paid:0,qty:0,n:0});
                const point=days.get(row.date);
                row.daily=point;
                point.n++;
                point.paid+=row.paid;
                point.qty+=row.qty;
                point.value=point.paid/point.qty;
            }
        }
        return results.sort((a,b)=>b.count-a.count || (b.rows[0].date||'').localeCompare(a.rows[0].date||'') ||
            a.latest.name.localeCompare(b.latest.name));
    }

    function create({esc,icon,photo,day,money,selected}) {
        const locale=window.interfaceFormats?.language;
        const medium=new Intl.DateTimeFormat(locale,{month:'short',day:'numeric',year:'numeric'});
        const stamp=date=>medium.format(new Date(date+'T12:00:00'));
        const trips=n=>n===1?'1 trip':n+' trips';
        const description=line=>[line.brand,line.variant,line.size || line.package_size].filter(Boolean).join(' · ');
        const dateLabel=line=>day(line.group,medium);
        const formats=new Map();
        function rate(value,currency) {
            // Retain precision for low per-gram / per-ounce prices.
            const precision=value>0 && value<0.1?4:2;
            const key=currency+':'+precision;
            if (!formats.has(key)) {
                const options=/^[A-Z]{3}$/.test(currency)?{style:'currency',currency}:{minimumFractionDigits:2};
                formats.set(key,new Intl.NumberFormat(window.interfaceFormats?.numberLocale,{...options,maximumFractionDigits:precision}));
            }
            return formats.get(key).format(value);
        }
        function priceLabel(row) {
            if (!row) return 'No price saved';
            if (row.perUnit==null) return `${money(row.paid,row.currency)} total`;
            return `${rate(row.perUnit,row.currency)} / ${row.unit}`;
        }
        function latestPrice(product) {
            const row=product.priced[0];
            return priceLabel(row?.daily ? {...row,perUnit:row.daily.value} : row);
        }
        function priceButton(line) {
            const label=esc('Price history for '+line.name);
            return `<button type="button" class="ph-history-link" data-ph="price-item" data-id="${esc(line.uid)}"
                aria-label="${label}" title="${label}">${icon('trend')}</button>`;
        }
        function frequent(products) {
            const max=products[0].count;
            const items=products.map(p=>{
                const line=p.latest;
                const label=description(line);
                return `<div class="ph-entry">
                    <button type="button" class="ph-item ph-repeat" data-purchase="${esc(line.uid)}" aria-pressed="${selected.has(line.uid)}">
                        <span class="ph-mark">${icon('check')}</span>
                        ${photo(p.photo)}
                        <span class="ph-label">${esc(line.name)}${label?`<small>${esc(label)}</small>`:''}</span>
                        <span class="ph-frequency">${trips(p.count)}<span aria-hidden="true" style="--share:${100*p.count/max}%"></span></span>
                        <span class="ph-last">${esc(dateLabel(line))}<small>${esc(storeName(line))}</small></span>
                        <span class="ph-last-price">${esc(latestPrice(p))}</span>
                    </button>
                    ${priceButton(line)}
                </div>`;
            }).join('');
            return `<div class="ph-flex ph-repeat-head">
                <div><h2>Frequently purchased</h2><p>Items bought on two or more trips. Select items to buy again.</p></div>
                <button type="button" class="shop-link" data-ph="all">Select all</button>
            </div>
            <div class="ph-repeat-columns" aria-hidden="true"><span>Item</span><span>Frequency</span><span>Last purchase</span><span>Last recorded price</span></div>
            ${items}`;
        }
        function priceList(products) {
            let heading='';
            return products.map(product=>{
                const {latest,photo:image,priced,count}=product;
                const section=priced.length?'Recorded prices':'No price saved';
                const first=section!==heading;
                heading=section;
                return `${first?`<h2>${heading}</h2>`:''}
                    <button type="button" class="ph-trip ph-product" data-product="${esc(latest.uid)}">
                        ${photo(image)}<span class="ph-label"><strong>${esc(latest.name)}</strong>
                            <small>${esc([description(latest),trips(count)].filter(Boolean).join(' · '))}</small></span>
                        ${priced.length?`<b>${esc(latestPrice(product))}</b>`:''}${icon('next')}
                    </button>`;
            }).join('');
        }
        function plot(values,currency) {
            const points=values.slice().reverse();
            const prices=points.map(p=>p.value);
            const low=Math.min(...prices), high=Math.max(...prices);
            const buffer=high===low ? Math.max(0.01,low*.05) : (high-low)*.16;
            const min=Math.max(0,low-buffer), max=high+buffer;
            const start=Date.parse(points[0].date), span=Date.parse(points.at(-1).date)-start;
            const xy=points.map(p=>({
                x:100*(Date.parse(p.date)-start)/span, y:100*(max-p.value)/(max-min),
                label:`${stamp(p.date)} · ${rate(p.value,currency)}`
            }));
            const coordinates=xy.map(({x,y})=>x+','+y).join(' ');
            const ticks=[max,(max+min)/2,min].map((v,i)=>`<span style="top:${50*i}%">${esc(rate(v,currency))}</span>`);
            const dots=xy.map(({x,y,label})=>`<i style="left:${x}%;top:${y}%" title="${esc(label)}"></i>`).join('');
            return `<div class="ph-chart" role="img" aria-label="${esc('Daily unit prices. '+xy.map(p=>p.label).join(', '))}">
                <div class="ph-axis">${ticks.join('')}</div>
                <div class="ph-graph">
                    <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                        <path d="M0 0H100 M0 50H100 M0 100H100" stroke-dasharray="4 5"/>
                        <polygon points="0,100 ${coordinates} 100,100"/>
                        <polyline points="${coordinates}"/>
                    </svg>${dots}
                    <div class="ph-period"><span>${esc(stamp(points[0].date))}</span><span>${esc(stamp(points.at(-1).date))}</span></div>
                </div>
            </div>`;
        }
        function trend(product,index) {
            const series=[...product.series.values()];
            if (!series.length) {
                const explanation=product.priced.length?'A dated purchase with a quantity is needed to calculate a unit price.':
                    'No item price was saved. Prices from itemized receipts will appear here.';
                return `<p class="ph-price-note">${explanation}</p>`;
            }
            const {days,currency,unit}=series[index];
            const values=[...days.values()];
            const [last,previous]=values;
            const label=s=>(s.currency || 'Currency not recorded')+' / '+s.unit;
            const selector=series.length===1?`<span>${esc(label(series[0]))}</span>`:
                `<select data-series aria-label="Currency and unit">${series.map((s,i)=>`<option value="${i}" ${i===index?'selected':''}>${esc(label(s))}</option>`).join('')}</select>`;
            const fmt=value=>esc(rate(value,currency));
            const diff=previous ? last.value-previous.value : 0;
            const delta=previous ? (fmt(previous.value)===fmt(last.value)?'Unchanged':`${diff>0?'+':'−'}${fmt(Math.abs(diff))}`) : '';
            const latest=`<div><dt>Latest</dt><dd>${fmt(last.value)}</dd></div>`;
            const prices=values.map(p=>p.value);
            const change=previous?`<div><dt>Since previous</dt><dd class="${diff<0?'ph-lower':''}">${delta}</dd></div>`:'';
            const lowest=previous?`<div><dt>Lowest</dt><dd>${fmt(Math.min(...prices))}</dd></div>`:'';
            return `<section class="ph-trend">
                <div class="ph-flex"><h3>Unit price</h3>${selector}</div>
                <dl>${latest}${change}${lowest}</dl>
                ${previous?plot(values,currency):'<p class="ph-price-note">A second purchase date will show the price trend.</p>'}
                ${values.some(v=>v.n>1)?'<small>Multiple purchases on the same date are averaged by quantity.</small>':''}
            </section>`;
        }
        function details(product,index=0) {
            const {latest,rows,count}=product;
            const caption=[description(latest),trips(count)].filter(Boolean).join(' · ');
            const records=rows.map(row=>{
                const {line,paid,currency,perUnit,qty}=row;
                const total=paid==null?'No price saved':money(paid,currency);
                const quantityText=qty?[line.quantity,line.unit].filter(Boolean).join(' '):'—';
                return `<button class="ph-visit" type="button" data-ph="visit" data-id="${esc(line.uid)}" title="View purchase">
                    <span>${esc(storeName(line))}<small>${esc(dateLabel(line))}</small></span>
                    <span class="ph-visit-qty">${esc(quantityText)}</span>
                    <span class="ph-visit-paid">${esc(total)}${perUnit!=null?`<small>${esc(priceLabel(row))}</small>`:''}</span>
                    ${icon('next')}
                </button>`;
            }).join('');
            return `<header class="ph-heading ph-price-heading">${photo(product.photo)}
                    <div><h2 tabindex="-1">${esc(latest.name)}</h2><p>${esc(caption)}</p></div>
                </header>
                ${trend(product,index)}
                <h3 class="ph-records">Purchases${rows.length>1?`<small>${rows.length} matches</small>`:''}</h3>
                <div class="ph-visit-columns"><span>Store and date</span><span>Quantity</span><span>Paid</span></div>
                <div class="ph-visits">${records}</div>`;
        }
        return {frequent,priceButton,priceList,details,trend};
    }
    return {create,products,productKey};
})();
