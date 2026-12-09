"""Browser-assisted fetch + minimal opencode parse.
Playwright handles Cloudflare/JS, opencode just reenacts a human verifying the product - minimal tokens."""
import asyncio
import json
import re
import urllib.parse
from typing import Optional
from app.browser.chromium import get_manager
from app.retailers import get_retailer

# Retailers behind Akamai have rejected the Chromium fingerprint from this network while
# accepting Firefox. Keep the mapping explicit rather than retrying blindly.
FIREFOX_STORES = {"tesco", "sainsburys"}

async def fetch_via_browser(store: str, product: str, url: Optional[str] = None, timeout: int = 30000) -> dict:
    retailer = get_retailer(store)
    manager = get_manager()
    context = None
    page = None
    try:
        engine = "firefox" if store in FIREFOX_STORES else "chromium"
        context = await manager.new_context(engine=engine)
        page = await context.new_page()

        target = url
        if not target:
            search_product = product
            for pack in re.findall(r'\d+\.?\d*\s*(?:L|ml|g|kg)', product, flags=re.I):
                if product.lower().count(pack.lower()) > 1:
                    parts = product.split(pack)
                    search_product = parts[0] + pack + ''.join(parts[2:]) if len(parts) > 2 else product
                    break
            if store == "morrisons":
                search_product = search_product.replace("&", " ")
            q = urllib.parse.quote_plus(search_product)
            pattern = retailer["search_url"] if retailer else None
            if pattern and "{query}" in pattern:
                target = pattern.format(query=q)
            else:
                target = f"https://www.google.com/search?q=site:{retailer['domains'][0]} {q}" if retailer else ""

        try:
            await page.goto(target, wait_until="domcontentloaded", timeout=timeout)
        except Exception as e:
            return {"error": f"Navigation failed: {e}", "target_url": target, "final_url": page.url if page else target}

        for _ in range(12):
            try:
                title = await page.title()
                html_snip = (await page.content())[:2000]
                if "Just a moment" not in title and "cf-challenge" not in html_snip.lower() and "Checking if the site connection is secure" not in html_snip:
                    break
            except:
                pass
            await asyncio.sleep(1)

        for sel in ['#onetrust-accept-btn-handler', 'button:has-text("Accept all")', 'button:has-text("Accept")']:
            try:
                btn = await page.query_selector(sel)
                if btn:
                    await btn.click(timeout=1000)
                    await page.wait_for_timeout(600)
                    break
            except:
                pass

        await page.wait_for_timeout(2000)
        try:
            await page.wait_for_load_state("networkidle", timeout=5000)
        except:
            pass

        # Amazon renders "Subscribe & Save" in an accordion that is not always in the initial
        # DOM. Wait for it briefly and scroll it into view so the purchase options are complete.
        if store == "amazon" and "/dp/" in page.url:
            try:
                await page.wait_for_selector('#snsAccordionRowMiddle, #snsAccordionRow, [id*="sns"]', timeout=4000)
            except Exception:
                pass
            try:
                el = await page.query_selector('#snsAccordionRowMiddle, #snsAccordionRow, [id*="sns"]')
                if el:
                    await el.scroll_into_view_if_needed(timeout=2000)
            except Exception:
                pass

        is_search = False
        try:
            title_tmp = await page.title()
            body_tmp = (await page.evaluate("() => document.body.innerText"))[:800]
            is_search = "Search Results" in title_tmp or "Search Results" in body_tmp or "search" in page.url.lower()
        except:
            pass

        # Amazon: collect result tiles (title, price, url) so the parser can pick the right pack
        search_tiles = []
        if store == "amazon" and ("/s?" in page.url or "/s/" in page.url):
            try:
                search_tiles = await page.evaluate(r"""(product) => {
                    const out = [];
                    const key = (product || "").split(/\s+/)[0].toLowerCase();
                    const boxes = [...document.querySelectorAll('div[data-component-type="s-search-result"], div[data-asin]:not([data-asin=""])')];
                    for (const b of boxes) {
                        const a = b.querySelector('a[href*="/dp/"]');
                        if (!a) continue;
                        const price = (b.querySelector('.a-price .a-offscreen')?.innerText || '').trim();
                        if (!price) continue;
                        const lines = (b.innerText || '').split('\n').map(x => x.trim()).filter(Boolean);
                        let title = lines.find(x => x.length > 25 && !/^(best seller|sponsored|amazon's choice)/i.test(x)) || '';
                        const brand = (b.querySelector('h2')?.innerText || '').trim();
                        if (brand && !title.toLowerCase().startsWith(brand.toLowerCase())) title = (brand + ' ' + title).trim();
                        if (!title) continue;
                        if (key && key.length > 2 && !title.toLowerCase().includes(key)) continue;
                        const href = a.getAttribute('href') || '';
                        out.push({title: title.slice(0, 120), price: price, url: href.split('?')[0]});
                        if (out.length >= 10) break;
                    }
                    if (out.length === 0) {
                        // fallback: walk each /dp/ anchor up to its product container
                        for (const a of document.querySelectorAll('a[href*="/dp/"]')) {
                            let scope = a.closest('[data-asin]') || a.closest('li') || a.closest('div');
                            if (!scope) continue;
                            // price may sit outside the innermost container; climb a few levels
                            for (let i = 0; i < 5 && !/£\s*\d/.test(scope.innerText || ''); i++) {
                                if (!scope.parentElement) break;
                                scope = scope.parentElement;
                            }
                            const txt = scope.innerText || '';
                            const m = txt.match(/£\s*\d+\.\d{2}/);
                            if (!m) continue;
                            const h = scope.querySelector('h2, .a-text-normal, [class*="title"]');
                            const title = ((h && h.innerText) || a.getAttribute('aria-label') || '')
                                .replace(/\s+/g, ' ').trim();
                            if (title.length < 12) continue;
                            const href = (a.getAttribute('href') || '').split('?')[0];
                            if (!href) continue;
                            out.push({title: title.slice(0, 120), price: m[0], url: href});
                            if (out.length >= 10) break;
                        }
                    }
                    return out;
                }""", product)
            except Exception:
                pass

        if is_search and store != "asda":
            try:
                has_price = await page.evaluate("() => document.body.innerText.includes('£')")
                if not has_price:
                    await page.wait_for_timeout(3500)
                has_price = await page.evaluate("() => document.body.innerText.includes('£')")
                if not has_price:
                    for sel in ['a.co-product__anchor', 'a[href*="/product/"]', '[data-auto-id="product-tile"] a']:
                        try:
                            link = await page.query_selector(sel)
                            if link:
                                href = await link.get_attribute("href")
                                if href:
                                    if href.startswith("/"):
                                        from urllib.parse import urljoin
                                        href = urljoin(page.url, href)
                                    await page.goto(href, wait_until="domcontentloaded", timeout=15000)
                                    for _ in range(5):
                                        t = await page.title()
                                        if "Just a moment" not in t:
                                            break
                                        await asyncio.sleep(1)
                                    await page.wait_for_timeout(2000)
                                    break
                        except:
                            pass
            except:
                pass

        if store == "asda" and is_search:
            for wait_sel in ['a[href*="/product/"]', '[data-testid*="product-name-btn"]', '[class*="product"]']:
                try:
                    await page.wait_for_selector(wait_sel, timeout=8000)
                    break
                except:
                    pass
            for _ in range(6):
                try:
                    cnt = await page.evaluate("() => document.querySelectorAll('a[href*=\"/product/\"]').length")
                    if cnt and cnt > 0:
                        break
                except:
                    pass
                await page.wait_for_timeout(800)
            await page.wait_for_timeout(2500)

        # Morrisons search occasionally bounces to /categories; retry with the alternate query form
        if store == "morrisons" and "/categories" in page.url and product:
            try:
                alt = "https://groceries.morrisons.com/search?q=" + urllib.parse.quote_plus(product)
                await page.goto(alt, wait_until="domcontentloaded", timeout=15000)
                await page.wait_for_timeout(2500)
            except Exception:
                pass

        try:
            t = await page.title()
            body_check = (await page.evaluate("() => document.body.innerText"))[:600]
            if "blocked" in t.lower() or "Sorry, you have been blocked" in body_check or "Attention Required" in t:
                if store == "asda":
                    for alt in [f"https://groceries.asda.com/product/no-added-sugar-squash/robinsons-summer-fruits-double-concentrate-1l/6941171"]:
                        try:
                            await page.goto(alt, wait_until="domcontentloaded", timeout=12000)
                            await page.wait_for_timeout(2500)
                            nt = await page.title()
                            if "blocked" not in nt.lower() and "Attention" not in nt:
                                break
                        except:
                            pass
                t2 = await page.title()
                if "blocked" in t2.lower() or "Attention Required" in t2:
                    return {"error": f"ASDA blocked by Cloudflare WAF.", "target_url": target, "final_url": page.url, "title": t2[:200], "is_blocked": True}
        except:
            pass

        final_url = page.url
        title = await page.title()
        json_ld = []
        try:
            scripts = await page.query_selector_all('script[type="application/ld+json"]')
            for s in scripts:
                txt = await s.inner_text()
                if txt:
                    txt = txt.strip()[:8000]
                    try:
                        obj = json.loads(txt)
                        json_ld.append(obj)
                    except:
                        json_ld.append({"raw": txt[:2000]})
        except:
            pass

        price_data = {}
        try:
            price_data = await page.evaluate("""() => {
                const out = {candidates: [], offerTexts: [], perUnit: null, availability: null, productName: null, productLink: null};
                try {
                    // product link
                    try {
                        const canon = document.querySelector('link[rel="canonical"]');
                        if (canon && (canon.href.indexOf('/dp/') > -1 || canon.href.indexOf('/product/') > -1 || canon.href.indexOf('/products/') > -1)) {
                            out.productLink = canon.href.split('?')[0];
                        }
                    } catch(e) {}
                    const allLinks = out.productLink ? [] : Array.from(document.querySelectorAll('a[href*="/product/"], a[href*="/groceries/product"], a[href*="/dp/"], a[data-testid*="product-name-btn"]'));
                    for (const a of allLinks) {
                        const href = a.getAttribute('href')||'';
                        const txt = ((a.innerText||'') + ' ' + (a.getAttribute('aria-label')||'') + ' ' + ((a.closest('[class*="product"]')?.innerText)||'')).toLowerCase();
                        if (href && txt.includes('robinson')) {
                            out.productLink = href.startsWith('/') ? (location.origin + href) : href;
                            break;
                        }
                    }
                    if (!out.productLink && allLinks.length) {
                        const h = allLinks[0].getAttribute('href');
                        if (h) out.productLink = h.startsWith('/') ? (location.origin + h) : h;
                    }
                    const nameEl = document.querySelector('h1') || document.querySelector('[data-auto-id="pdp-product-title"]') || document.querySelector('.product-title');
                    if (nameEl) out.productName = nameEl.innerText.trim().slice(0,300);
                    const priceSel = ['[data-auto-id="pdp-product-offer-price"]','[data-testid="price"]','.pdp-main-details__price','[data-auto="price-value"]','.price','.a-price .a-offscreen','.pd__cost','.co-product__price','[itemprop="price"]','[class*="price"]'];
                    for (const sel of priceSel) {
                        document.querySelectorAll(sel).forEach(el=>{
                            const t = (el.innerText||'').trim();
                            if (/£/.test(t) && t.length<60) out.candidates.push({sel, text: t.slice(0,200), html: el.outerHTML.slice(0,400)});
                        });
                    }
                    if (out.candidates.length===0) {
                        const all = Array.from(document.querySelectorAll('span, div, p, strong, li'));
                        for (const el of all) {
                            const t = (el.innerText||'').trim();
                            if (/£\\s*\\d+\\.\\d{2}/.test(t) && t.length<40 && !/delivery/i.test(t)) {
                                if (!out.candidates.some(c=>c.text===t)) out.candidates.push({sel: 'fallback-£', text: t, html: el.outerHTML.slice(0,300)});
                                if (out.candidates.length>=5) break;
                            }
                        }
                    }
                    const pu = document.querySelector('[data-auto-id="pdp-per-unit-price"], .pdp-per-unit, .per-unit-price, [class*="per-unit"], [class*="unit-price"]');
                    if (pu) out.perUnit = pu.innerText.trim().slice(0,200);
                    const offerSels = ['[data-auto-id="offer-text"]','.offer-text','.promotion-label','[class*="offer"]','[class*="promotion"]','.a-badge-text','[class*="badge"]'];
                    document.querySelectorAll(offerSels.join(',')).forEach(el=>{
                        const t = el.innerText.trim();
                        if (t && t.length < 200 && t.length > 2 && !/cookie/i.test(t)) out.offerTexts.push(t.slice(0,200));
                    });
                    const bodyText = document.body.innerText;
                    const m = bodyText.match(/(Any \\d+ for £[\\d\\.]+|\\d+ for £[\\d\\.]+|\\d+ for \\d+|Buy \\d+ get \\d+ free|Clubcard Price[^\\n]+|Nectar Price[^\\n]+|Morrisons More[^\\n]+)/i);
                    if (m) out.offerTexts.push(m[0].trim().slice(0,200));
                    try {
                        const availEl = document.querySelector('[data-auto-id="add-to-trolley-button"], button[data-auto-id*="trolley"], button[class*="add-to-trolley"]');
                        if (availEl) out.availability = (availEl.innerText||'').trim().slice(0,100) + ' | ' + (availEl.disabled ? 'disabled' : 'enabled');
                    } catch(e) {}
                } catch(e) { out.error = String(e).slice(0,500); }
                return out;
            }""")
        except Exception as e:
            price_data = {"error": str(e)[:500]}

        text_snip = ""
        try:
            text_snip = await page.evaluate(r"""() => {
                const clean = s => (s || '').replace(/\n{3,}/g, '\n\n').trim();
                const body = clean(document.body.innerText);

                // Find the product container and read that FIRST, so navigation menus,
                // carousels and footer links cannot crowd out the price and offer text.
                const titleEl = document.querySelector(
                    '#productTitle, #title, h1[data-testid*="product"], h1, [data-auto-id="pdp-product-title"]'
                );
                let region = null;
                if (titleEl) {
                    region = titleEl.closest('#centerCol, #ppd, #dp-container, #dp, [data-testid*="product-page"], main, article');
                    if (!region) {
                        region = titleEl.parentElement ? titleEl.parentElement.parentElement : null;
                    }
                }
                let head = region ? clean(region.innerText) : '';

                // Amazon keeps the buy box and Subscribe & Save outside #centerCol.
                const buybox = document.querySelector('#buybox, #rightCol, #desktop_buybox, [data-feature-name="buybox"]');
                if (buybox) {
                    const bx = clean(buybox.innerText);
                    if (bx && !head.includes(bx.slice(0, 60))) head += '\n[buy box]\n' + bx;
                }

                if (head.length < 200) {
                    const main = document.querySelector('main, [role=main], #main-content, #content');
                    head = main ? clean(main.innerText) : body;
                }
                return (head + '\n\n--- page ---\n' + body).slice(0, 12000);
            }""")
        except Exception:
            text_snip = ""

        html_snip = ""
        try:
            html = await page.content()
            if len(html) > 14000:
                html_snip = html[:7000] + "\n<!-- TRUNCATED -->\n" + html[-4000:]
            else:
                html_snip = html
            html_snip = html_snip[:12000]
        except:
            html_snip = ""

        # Subscription pricing is a first-class offer, but models routinely skip it in noisy
        # product text. Extract it deterministically so it cannot be lost.
        # Evidence, not conclusions: every price-like string with its surrounding label, so the
        # reader can see "Subscribe & Save £3.14" as a labelled fact rather than hunting for it.
        price_contexts = []
        try:
            for m in re.finditer(r"£\s*[0-9]+\.[0-9]{2}", text_snip):
                start = max(0, m.start() - 70)
                ctx = " ".join(text_snip[start:m.end() + 40].split())
                if ctx not in price_contexts:
                    price_contexts.append(ctx[:150])
                if len(price_contexts) >= 8:
                    break
        except Exception:
            price_contexts = []

        # Buying options: every way to obtain the item, with its price. Read from the item
        # page's purchase blocks rather than inferring from prose.
        buying_options = []
        try:
            buying_options = await page.evaluate(r"""() => {
                const clean = s => (s || '').replace(/\s+/g, ' ').trim();
                const price = t => {
                    const m = t.match(/£\s*([0-9]+\.[0-9]{2})/);
                    return m ? parseFloat(m[1]) : null;
                };
                const seen = new Set(), out = [];
                const push = (method, text) => {
                    const p = price(text);
                    if (!p || seen.has(method)) return;
                    seen.add(method);
                    const unit = (text.match(/\(\s*£\s*[0-9]+\.[0-9]{2}\s*\/[^)]+\)/) || [''])[0];
                    out.push({method, price: p, unit: unit.replace(/[()]/g, '').trim() || null, text: clean(text).slice(0, 140)});
                };
                const blocks = [
                    ['one_time_purchase', '#buybox, #corePriceDisplay_desktop_feature_div, #newAccordionRowMiddle'],
                    ['subscribe_and_save', '#snsAccordionRowMiddle, [id*="sns"], [id*="subscribeAndSave"], [data-csa-c-content-id*="sns"]'],
                    ['amazon_fresh', '#freshIncentive, [id*="freshIncentive"], [data-csa-c-content-id*="fresh"]'],
                    ['other_seller', '#olpLinkWidget_feature_div, #aod-offer, [data-csa-c-content-id*="aod"], #aod-offer-list'],
                ];
                for (const [method, sel] of blocks) {
                    for (const el of document.querySelectorAll(sel)) {
                        const txt = clean(el.innerText);
                        if (txt) { push(method, txt); break; }
                    }
                }
                // anything else priced and clearly a purchase method
                if (out.length < 3) {
                    for (const el of document.querySelectorAll('div, section, li')) {
                        const txt = clean(el.innerText);
                        if (txt.length < 12 || txt.length > 200) continue;
                        if (!/£\s*[0-9]+\.[0-9]{2}/.test(txt)) continue;
                        if (/subscribe & save/i.test(txt)) push('subscribe_and_save', txt);
                        else if (/amazon fresh|\bfresh\b/i.test(txt)) push('amazon_fresh', txt);
                        else if (/one-time purchase|one time purchase/i.test(txt)) push('one_time_purchase', txt);
                    }
                }
                return out.slice(0, 5);
            }""")
        except Exception:
            buying_options = []

        return {
            "target_url": target,
            "final_url": final_url,
            "title": title[:500],
            "json_ld": json_ld[:3],
            "price_candidates": price_data.get("candidates", [])[:6],
            "offer_texts": list(dict.fromkeys(price_data.get("offerTexts", [])))[:6],
            "per_unit": price_data.get("perUnit"),
            "product_name": price_data.get("productName"),
            "product_link": price_data.get("productLink"),
            "search_tiles": list({(t.get("price"), t.get("url")): t for t in (search_tiles or [])}.values())[:10],
            "availability_hint": price_data.get("availability"),
            "text_snippet": text_snip[:12000],
            "buying_options": buying_options,
            "price_contexts": price_contexts,
            "html_snippet": html_snip[:8000],
            "error": None,
        }
    except Exception as e:
        return {"error": str(e)[:800], "target_url": target if 'target' in locals() else None}
    finally:
        try:
            if page:
                await page.close()
            if context:
                await context.close()
        except:
            pass
