# MPCP design system

What the screens are built from, and why each value is what it is. It describes the system as it
stands after the visual pass of 2027-01-01 — it is a record, not an aspiration. Where something is
still inconsistent, this document says so rather than describing the intention.

Tokens live in one place: the `:root` block at the top of `index.html`. Nothing below should ever
reintroduce a raw colour or a raw font size.

---

## 1. The one rule

**A token or nothing.** Every colour, size and space used by a screen comes from a custom
property. The reason is not tidiness: it is that `@media print` (§7) re-points the whole palette
at paper by redefining eleven tokens. That only works while the screens ask for tokens. A raw
`#fee2e2` is invisible to it, which is exactly how the app ended up printing a near-black page.

## 2. Colour

The identity is a dark surface with the Sipradi red as the accent. The pass did not change it.

### Surfaces, darkest to lightest

| Token | Value | Use |
|---|---|---|
| `--bg` | `#0A0E1A` | the page |
| `--bg-2` | `#0F1422` | sunken areas |
| `--bg-3` | `#141828` | inputs, wells |
| `--surface` | `#1A1F30` | cards |
| `--surface-2` | `#1F253A` | raised rows, panels on cards |
| `--surface-3` | `#252B40` | hover, the lightest thing on screen |

### Text

| Token | Value | Contrast on `--surface-3` (the worst case) |
|---|---|---|
| `--text` | `#F0F4FF` | 12.74:1 |
| `--text-2` | `#B8C4E0` | 8.02:1 |
| `--muted` | `#8793B1` | **4.56:1** |

`--muted` was `#6B7A9F` and failed WCAG AA for body text on five of the six surfaces above
(3.28:1 on `--surface-3`, 3.83:1 on `--surface`). It is the same hue and saturation, lighter.
**If you darken it again, check it against `--surface-3`, not against the page.**

### Accents

`--red #FF2D3A` · `--amber #FFB020` · `--green #10DF8A` · `--blue #2D9EFF` ·
`--violet #8B5CF6` · `--cyan #00E5FF` · `--pink #FF4DC4`

All pass AA on `--bg` (4.55:1 at worst, for violet). Red, amber and green carry meaning — failure,
warning, compliant — and the RAG bands in `services/scoring_service.py` are the only authority on
which is which. Blue, violet, cyan and pink are decorative and must never be the only carrier of a
status.

### Status tints

A dark theme tints the surface; it does not lay a light card on it.

`--tint-red` · `--tint-amber` · `--tint-green` · `--tint-blue` · `--tint-violet` ·
`--tint-neutral` — each `rgba(<accent>, .12)`.

These replaced 58 light backgrounds (`#fee2e2`, `#fffbeb`, `#f8fafc`, …) left over from an earlier
light design, which showed as cream blocks in the middle of dark screens — most visibly the
exception dashboard. Their 78 dark foreground colours (`#b91c1c`, `#92400e`, …) moved to the
matching accent in the same pass, because a tint and its ink have to move together.

## 3. Type

Base is 13px. The scale:

| Token | Value | Use |
|---|---|---|
| `--fs-xs` | 12px | micro labels, badges, table meta |
| `--fs-sm` | 13px | body, table cells |
| `--fs-md` | 14px | card titles, emphasis |
| `--fs-lg` | 16px | section headings |
| `--fs-xl` | 20px | panel figures |
| `--fs-2xl` | 24px | card figures |
| `--fs-3xl` | 32px | hero figures |

**12px is the floor.** The app previously rendered 211 strings at 8–11px, including 9px table
content. Text below 12px is an anti-pattern for anything a person reads, and this is a screen
people read for an hour at month end.

A consequence worth stating: `.text-xs` and `.text-xxs` now resolve to the same size. Emphasis
below body size is carried by **weight, colour and letter-spacing**, never by shrinking the text
further. `font-family:var(--font-head)` + `font-weight:700` + `letter-spacing:.6px` +
`text-transform:uppercase` is the established "small label" treatment; use it instead of 10px.

Fonts: `--font-head` and `--font-body` are both Inter; `--font-mono` is JetBrains Mono and is used
for references (`A-CP-1`), periods and anything the eye has to compare down a column.

## 4. Space

`--space-1` 4 · `--space-2` 8 · `--space-3` 12 · `--space-4` 16 · `--space-5` 24 · `--space-6` 32.

A 4px base. Gaps and padding previously came in eight arbitrary values (4, 5, 6, 8, 10, 12, 14,
16); these are the six they collapse to.

> **Known gap, stated plainly.** The tokens are used by the stylesheet, but `index.html` still
> carries ~999 inline `style=` attributes with raw pixel spacing, and those were not migrated.
> The scale is therefore real in CSS and advisory in markup. Migrating the inline styles is a
> mechanical change with real regression surface and deserves its own pass; until then, **new**
> markup should use the tokens or a class, not a raw value.

## 5. Shape and depth

`--radius` 8px, with 10px on `.card` and 6px on small controls. `--shadow`, `--shadow-md`,
`--shadow-lg` for elevation; `--shadow-glow` is decorative and belongs only on the active
navigation tab and focus states. All four are `none` in print.

## 6. Layout and responsive

`#app` is `max-width:1400px` centred with 22px/24px gutters. Three breakpoints, each with a job:

| Breakpoint | What changes | Why |
|---|---|---|
| `≤1200px` | gutters tighten to 16px; the nav scrolls horizontally | a 1280 laptop was getting desktop gutters and an overflowing nav row |
| `≤900px` | every `.grid-*` collapses to one column; the header wraps | the original and only rule |
| `≤640px` | the header and the user badge scroll within themselves; figures step down a size | the badge is fixed-width and declares `flex-shrink:0` inline, which made the page 96px wider than a phone viewport |

Verified: **zero horizontal overflow at 1024, 760 and 420px.** Horizontal page scroll is the
defect to watch for — measure it with
`document.documentElement.scrollWidth - clientWidth`, not by eye.

**The floor is a tablet, not a phone.** The app is a dense monthly-review tool used at a desk. It
must not *break* at 420px, and it does not, but no layout below 640px is designed for — it is
made survivable.

## 7. Print

The app had no print styles at all: `Ctrl+P` printed the dark interface, navigation and all.

Print works by **redefining the tokens**, not by restyling the rules — surfaces become white, text
becomes near-black, and each accent becomes a darker version of the same hue that carries on
paper (`--red` → `#B91C1C`, `--green` → `#15803D`, and so on — all seven pass AA on white, 5.02:1
at worst). Chrome that cannot be used on paper
is hidden: header, nav, buttons, toasts, the animated background. `break-inside:avoid` protects
cards, rows and stat boxes; `thead` repeats across pages.

**Charts are the exception.** A `<canvas>` is a bitmap the stylesheet cannot recolour, so chart
labels drawn light would vanish on white. Charts keep a dark panel behind them in print and stay
legible. If charts ever need to print light, the fix is in the Chart.js options, not here.

The org-hierarchy print view (`printOrgTree()`) is a **separate document** written into a popup.
It is light by design and shares no token with the app. It previously set
`background:var(--bg);color:var(--text)` — both undefined in that document, so it only looked
right by accident. It now states its own colours.

## 8. What this pass did not do

- **The ~999 inline styles** (§4). The largest remaining inconsistency.
- **Chart colours.** Chart.js is configured in JavaScript with its own literals; it does not read
  these tokens. A chart and a badge showing the same status can still disagree.
- **A component inventory.** There is no catalogue of button, badge and card variants; the same
  visual treatment is written several ways in different screens.
- **Motion.** Animations exist (`slideUpCard`, tab transitions) but follow no timing scale, and
  nothing honours `prefers-reduced-motion`.

These are recorded in `TODOS.md`. Nothing above is blocked on them.

## 9. How to check a change

```bash
node tools/render_check.mjs                  # 15 screens in a stub DOM, ~1s
python tools/browser_check.py --user heada   # 14 screens in a real browser, with screenshots
python tools/browser_check.py --user staffa  # the staff view
python tools/browser_check.py --user admin_demo
```

The browser check asserts names, contrast-independent structure and 24×24 targets, and writes a
screenshot per screen. **It cannot tell you whether a screen looks right** — that is what this
document is for. It also cannot see print or narrow viewports; for those, emulate the media and
measure the overflow as §6 describes.
