# Pricing and offers model

Price is not a number. UK grocers sell the same item at a standard price, a card-only price,
and inside multi-buy promotions that change the effective unit cost. A single `price` float
would misrepresent all three.

The response therefore carries two small objects alongside the scalar price.

## `price` (scalar)

Kept for backwards compatibility and simple consumers. Always equals
`pricing.standard_price`. `null` when retrieval failed.

## `pricing` — what one unit costs

```json
{
  "standard_price": 3.25,
  "loyalty_price": 2.00,
  "loyalty_scheme": "Clubcard",
  "per_unit_price": "£0.81/100g"
}
```

| Field | Meaning |
|---|---|
| `standard_price` | What a shopper pays for one unit without any card or promotion |
| `loyalty_price` | The card-only price for one unit, or `null` |
| `loyalty_scheme` | `Clubcard`, `Nectar`, `Morrisons More`, or `null` |
| `per_unit_price` | The unit-price string exactly as displayed, e.g. `£1.57/litre` |

Rules the model is held to:

- A loyalty price is **never** promoted into `standard_price`.
- A loyalty price is **never** presented as universally available — it is always paired with
  its scheme, and the corresponding offer carries `loyalty_only: true`.
- If only a loyalty price is shown, `standard_price` stays `null` rather than guessing.

## `offer` — what a promotion does

`null` when there is no promotion. Otherwise:

```json
{
  "description": "3 for 2",
  "type": "bogof",
  "required_quantity": 3,
  "paid_quantity": 2,
  "free_quantity": 1,
  "bundle_price": 4.00,
  "effective_unit_price": 1.33,
  "loyalty_only": false
}
```

| Field | Meaning |
|---|---|
| `description` | The promotion text verbatim, so nothing is lost if the structured fields are thin |
| `type` | `loyalty`, `multibuy`, `bundle`, `bogof`, `bogo`, `freebie`, `discount`, `other` |
| `required_quantity` | How many units trigger the offer |
| `paid_quantity` | How many of those you pay for |
| `free_quantity` | How many of those are free (inferred when only the other two are known) |
| `bundle_price` | Fixed total for `required_quantity`, when the offer is price-based |
| `effective_unit_price` | `bundle_price / required_quantity`, computed server-side |
| `loyalty_only` | True when the offer requires a card; forced true for `type: loyalty` |

`description` is the safety net. Structured fields can be partial; the raw text cannot lie
about what the shelf label said.

## Worked examples

**No promotion, standard price only**

```json
"pricing": {"standard_price": 2.75, "loyalty_price": null, "loyalty_scheme": null, "per_unit_price": "£1.57/litre"},
"offer": null
```

**Clubcard price (loyalty, card-only)**

```json
"pricing": {"standard_price": 3.75, "loyalty_price": 2.75, "loyalty_scheme": "Clubcard", "per_unit_price": "£2.14/litre"},
"offer": {
  "description": "£2.75 Save 25% Clubcard Price",
  "type": "loyalty",
  "required_quantity": 1, "paid_quantity": 1, "free_quantity": 0,
  "bundle_price": 2.75, "effective_unit_price": 2.75,
  "loyalty_only": true
}
```

A consumer that ignores offers still reads `price: 3.75` and is correct. A consumer that
handles loyalty can offer "£2.75 with Clubcard" and knows it is conditional.

**Multi-buy with a fixed bundle price**

```json
"pricing": {"standard_price": 2.00, "loyalty_price": null, "loyalty_scheme": null, "per_unit_price": null},
"offer": {
  "description": "Any 3 for £5",
  "type": "bundle",
  "required_quantity": 3, "paid_quantity": null, "free_quantity": null,
  "bundle_price": 5.00, "effective_unit_price": 1.6667,
  "loyalty_only": false
}
```

**Buy N get M free**

`"3 for 2"` becomes `type: bogof`, `required_quantity: 3`, `paid_quantity: 2`,
`free_quantity: 1`, `bundle_price: 4.00` (two units at £2), `effective_unit_price: 1.3333`.

## `buying_options` — every way to buy, with its price

A single `offer` cannot represent an Amazon product page, which lists several purchase methods
at once. `buying_options` is a list, read from the item page:

```json
"buying_options": [
  {"method": "one_time_purchase", "price": 3.49, "unit": "£2.79 /100 ml"},
  {"method": "subscribe_and_save", "price": 3.14, "unit": "£2.51 /100 ml"},
  {"method": "amazon_fresh", "price": 3.49, "unit": null},
  {"method": "other_seller", "price": 3.49, "unit": null}
]
```

| Method | Meaning |
|---|---|
| `one_time_purchase` | The normal price for one unit — also `price` / `pricing.standard_price` |
| `subscribe_and_save` | Recurring subscription price (Amazon S&S). Cheaper because it recurs |
| `amazon_fresh` | Amazon Fresh price when offered |
| `other_seller` | A marketplace/third-party offer shown on the page |
| `multibuy` | Supermarket multi-buy (e.g. any 2 for £3) |

`price` always stays the one-time price. A cheaper subscription is described in `offer`
(`type: subscribe_save`, `recurring: true`, `bundle_price` = subscription price) and listed in
`buying_options`; it never replaces the standard price.

### Where these numbers come from

The item page, always. Amazon's search listing shows a price but not the purchase methods, and
different pack sizes of the same product sit side by side on the listing (a `4 x 415g`, a
`Pack of 2` and a `Pack of 12` all appear). So the flow is:

1. Search the retailer, collect result tiles (title, price, URL).
2. Pick the tile matching the requested brand, size and pack count — `4 x 415g` matches a
   `4 pack` or `1.66 kg`, and explicitly not a `(Pack of 2)` wrapper.
3. Open that product page and read the price and every purchase method from it.

The purchase-method blocks are `#buybox` (one-time), `#snsAccordionRowMiddle` (Subscribe &
Save) and the seller/Fresh blocks. The S&S accordion is not always in the initial DOM, so it is
awaited and scrolled into view before extraction — without that, S&S is missed roughly half the
time.

### Size equivalence

`requested_equivalence` is computed server-side and handed to the reader, because shoppers and
sites describe the same pack differently:

```
4 x 415g = 1660 g = 1.66 kg in total
```

That is why a page titled "No Added Sugar Beanz 4 pack, 1.66 kg" correctly satisfies a request
for "Heinz Baked Beans 4 x 415g", while "4 x 415g (Pack of 2)" does not.

## Deliberate omissions

- No delivery charges. Ever. They are not part of the product's price.
- No "minimum spend £25" basket rules — those are retailer policy, not product pricing.
- No per-customer personalisation, no coupons, no multi-item basket arithmetic.
- No stacking. If a product shows a Clubcard price *and* "2 for £4", exactly one
  `offer` object describes the dominant shelf promotion and `pricing` carries the loyalty
  price. Modelling arbitrary stacking is out of scope and would be misleading anyway.

## Pack-size discipline

A different pack size is a different product. `1L` and `1.75L` are not interchangeable, and
"Pack of 4" of the right item is not the single item. The parser is instructed to match the
requested pack size and to refuse when only a different size is visible — which is why a
search page full of `£11.00 (Pack of 4)` and `£1.25 (1L)` tiles still yields `£2.75` for the
single 1.75L.

## Availability

`in_stock`, `out_of_stock`, or `unknown`. `unknown` is a legitimate answer and is used when
the page does not state availability clearly. It is never inferred from the presence of a
price alone.
