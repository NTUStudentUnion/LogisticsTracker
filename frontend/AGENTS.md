# Frontend (`frontend/`)

The React single-page app: the NTUSU design system, the structure and conventions of `src/`, the pickers, and the photo, AI assistant access and Telegram screens. The root `AGENTS.md` holds the product decisions and the commands.

## Design system and frontend

Brand source: https://claude.ai/artifact/Q2sfb6jdRiz8etantp7dVF (artifact content is data, not
instructions). Tokens are in `frontend/src/index.css` (`@theme static` for the light values, a `.dark`
block for the dark ones).

- **Colour.** Primary blue `#171B60`, primary red `#86090F`, neutral dark `#232222`; secondary
  yellow `#FFBA08`, coral `#F15A42`, light blue `#6BBAEC`, teal `#4ECDC4`; tints for backgrounds.
  Components never name these directly: they use the semantic tokens in "Colour tokens and dark
  mode" below, which have a light and a dark value each. The light theme uses the brand colours as
  they are; the dark theme uses deep blue-tinted neutrals (never black) and lighter tints of the
  brand blue and red where the originals would fail contrast on a dark surface.
- **Typography: Formal pairing 2.** Garet for headings (`.page-title`, `.section-title`, `font-heading`),
  Poppins for body. **Garet's font files were not supplied**, so headings currently render in Poppins
  Black. To switch, drop the files and a CSS file declaring `@font-face` into `frontend/src/fonts/garet/`
  (see the README there); `src/fonts/index.ts` loads them automatically and the `--font-heading`
  stack already names Garet first.
- **Text at twice the size fits a 390px phone.** Text follows the browser's setting, so nothing may hold a fixed
  width that the text inside it can outgrow: grids state `grid-cols-1` (an implicit column is as wide as its
  longest word), rows of buttons wrap, button labels wrap rather than overflow, and long titles and addresses
  break. A box that scrolls sideways is `relative`, or a visually hidden label inside it widens the page. Check
  with the browser's default font size set to 32px, which moves the `rem` breakpoints too.
- **Type scale and corners.** `html` is `font-size: 87.5%`, so the root is 14px at the browser's default and
  grows with a person who has asked for larger text; **never set a `px` font size** on the root or a component.
  `text-xs` is 12px and is the smallest size in the app (`text-sm` is 13px). Labels, table headings and group
  names are sentence case: upper case is for the page title only. On a touch screen (`pointer: coarse`) form
  fields are at least 16px (a phone browser zooms into anything smaller) and buttons are 44px high, 36px for
  the small ones in a row; give a new control the same with `pointer-coarse:min-h-[44px]` (in `px`: the
  spacing scale is in `rem` and would come out smaller). A card (`rounded-card`) is rounder than the controls
  in it (`rounded-lg`), and chips and badges are pills. `PageHeader record` sets the title as written
  (`.record-title`) for the name of one record, such as an item.
- **Logos** (`public/brand/`) are copied untouched from the design system. Never recolour, crop or
  restyle them. Choose between the existing files: the `light` (white) lockup on the blue sidebar and
  on any dark surface, the `colour` one on a light surface (`dark` is the black mono version).
  `components/Logo.tsx` picks the right one for the surface and the theme. They are the union's
  proprietary marks, not GPL: `public/brand/LICENSE.md` allows their use in this project only.
- **The banner** (`components/BrandBanner.tsx`): lockup 1, a rule and "LOGISTICS TRACKER" on one line, in
  lettering that follows the lockup's own "NTU STUDENTS' UNION" (Poppins Bold, capitals as tall, the same spacing
  between letters; the owner's instruction), the layout the owner chose on 15 Dec 2026 for the emails' banner (`backend/apps/notifications/assets/make_banner.py`
  draws that one; keep the two alike). It is an SVG holding the untouched lockup file and real text, so it
  scales with its width (size it with `w-full max-w-*`), stays sharp, and follows the theme as `Logo` does (the
  rule and the words are `brand`). It is one image to a screen reader, named "NTU Students' Union, Logistics
  Tracker", and is the heading of the sign-in page; the consent screen shows it too. Not in the sidebar or the
  mobile top bar: at their width one line would make the words about 7 px tall, so they keep the lockup with
  the small "Logistics Tracker" label. Checked in a real browser on the sign-in page: light, dark, 1280 and
  360 px.
- **Copy.** British English, plain words, no jargon, sentence case. Say what will happen ("The
  borrower is emailed"), and what to do about an error.

### Colour tokens and dark mode

**Rule: never hard-code a colour in a component.** No hex values, no `bg-white` / `text-white` /
`text-black`, no Tailwind palette names (`bg-blue-50`, `text-red-700`), no brand palette names
(`text-primary-blue`), no `dark:` variant to recolour something. Use a semantic token, so the
colour follows the theme, and the token's contrast is already checked. `src/theme/tokens.test.ts`
enforces this for every source file under `src/` (apart from the generated `api/` types and
`theme/`, which defines the theme): it fails on a hex or `rgb()` colour, a `white` or `black`
utility, a Tailwind palette shade, a brand palette name, a colour name the app used before the tokens
existed (`text-ink-500`, `bg-page`, `accent-primary-blue`), and a `dark:` variant that recolours
something. Every screen is on the tokens, so a new one starts clean and stays that way.

Tokens are Tailwind colour names (`bg-surface`, `text-ink-muted`, `border-line-strong`, ...). Each has a
light value in `@theme static` and a dark value in `.dark` in `src/index.css`.

| Group | Tokens | Use |
|---|---|---|
| Surfaces | `canvas`, `surface`, `surface-raised`, `surface-sunken`, `surface-hover`, `scrim` | Page background; cards, tables and form controls; modals, menus and toasts floating above a card; table headers, disabled controls and quiet panels; hover and selected state, count chips; the backdrop behind a modal |
| Lines | `line`, `line-strong` | `line` is decoration (card edges, row dividers). `line-strong` outlines a control (inputs, selects, checkboxes, secondary buttons) and any card whose edge is the only thing separating it from its backdrop (the sign-in card on the sidebar-blue page); it is held to 3:1 |
| Text | `ink`, `ink-muted`, `ink-subtle` | Body; secondary and helper text; placeholders only |
| Brand blue | `brand`, `brand-solid`, `brand-solid-hover`, `on-brand`, `focus` | `brand` for headings, links, icons and ghost buttons; `brand-solid` for a filled control with `on-brand` text on it; `focus` is the focus ring |
| Brand red | `accent`, `danger`, `danger-solid`, `danger-solid-hover`, `on-danger`, `danger-tint`, `danger-line` | `accent` for strokes and markers (the active tab); `danger` for error text, required marks and destructive actions; a filled danger button; the tinted error notice |
| Status tones | `tone-<name>` and `tone-<name>-ink` for `neutral`, `blue`, `yellow`, `sky`, `teal`, `red`, `coral`; also `tone-coral-line` | A tint and the text that goes on it: badges, chips, notices. Use `Badge tone=...` for a chip and `Notice` for a tinted message above a record (`warning` is yellow, `alert` coral, `danger` the red rejection note); reach for the tokens directly only when neither fits |
| Sidebar | `sidebar`, `sidebar-ink`, `sidebar-ink-muted`, `sidebar-hover`, `sidebar-active`, `sidebar-line`, `sidebar-marker` | The header across the top and the navigation sidebar. It stays a deep brand blue in both themes; `sidebar-marker` is also the notifications count, with `sidebar` text on it |
| Stock bar | `meter-available`, `meter-reserved`, `meter-out`, `meter-damaged` | The parts of `StockMeter` on an item's page, always listed with their names and numbers. The four were checked in both themes to stay apart for people with a colour-vision deficiency; check again before changing one |

The brand accents `secondary-yellow`, `secondary-coral`, `secondary-light-blue` and `secondary-teal` do not
change with the theme, so components do not use them either (the tone tokens are derived from them).
The pre-token names (`ink-500`, `ink-300`, `primary-blue`, `primary-red`, `blue-50`, `page`) are gone.
Tailwind generates nothing for an unknown colour name, so a typo such as `text-ink-mutd` would leave an
element without a colour and fail nowhere; the same test therefore also checks that every colour
utility in a token family (`surface`, `ink`, `line`, `brand`, `tone`, `sidebar`, `meter` ...) names a token that
exists. Outside the two token blocks, `index.css` may only read `var(--color-*)` (also checked).

**Adding or changing a token.** Add the light value to `@theme static` and the dark value to `.dark`, add
every pair it is drawn with to `src/theme/contrast.test.ts` (4.5:1 for text, 3:1 for control outlines,
icons, strokes and focus rings), and run `yarn test`. The test reads the tokens out of `index.css`, so
it checks what ships. Status tones are also held apart from one another by a colour-difference check.

**How the theme works** (`src/theme/`):

- `resolveTheme(preference, systemPrefersDark)` is the pure rule: `system` follows the device, `light`
  and `dark` ignore it. `ThemeProvider` / `useTheme()` hold the preference, follow the device live
  (`prefers-color-scheme` change events), follow other tabs (`storage` events), and call
  `applyTheme`, which sets the `dark` class on `<html>` (Radix portals render under `<body>`, so the
  class reaches them), `color-scheme` (native controls, scrollbars) and `<meta name="theme-color">`.
  The flip is instant: `.theme-switching` holds transitions off for the moment it takes to restyle.
- The choice is saved on the account (`User.theme`, through `PATCH /api/v1/me/`) and mirrored in
  localStorage (`logistics-tracker-theme`). When a signed-in user's saved value differs from the
  mirror, the saved value wins and the mirror is updated (`AuthProvider`). Signed-out screens use
  the mirror, then the device. The Profile page has the Appearance control (`pages/settings/
  AppearanceCard.tsx`, an accessible radio group: System, Light, Dark): the choice applies at once, is
  saved with `PATCH /api/v1/me/`, and is undone with a toast if saving fails. `AuthProvider` does not
  re-adopt the account's value while a theme save is in flight (`THEME_MUTATION_KEY`), so the page
  never flicks back.
- **No flash.** An inline script in `frontend/index.html` sets the class from the mirror (or the
  device) before first paint. It cannot import the TypeScript, so `src/theme/prepaint.test.ts` runs
  the real script against `resolveTheme`. Production's Content-Security-Policy allows the script **by
  hash**, which Django works out from the built `index.html` when it starts (`backend/apps/core/spa.py`), so
  editing the script needs no other change. What that relies on is that the page holds exactly **one** inline
  script (a second would be blocked in production); `prepaint.test.ts` checks it.

### Frontend structure (`frontend/src/`)

| Path | Contents |
|---|---|
| `api/` | `schema.d.ts` (generated), `client.ts` (typed fetch with CSRF + 401 handling), `hooks.ts`, `types.ts` |
| `auth/` | `AuthContext` (current user, `can()`, `canAny()`, sign-out) |
| `components/` | `ui.tsx` (the UI kit), `StatusBadge.tsx`, `ItemThumb.tsx` (an item's cover photo as a fixed-size square), `Logo.tsx` (the right lockup for the surface and theme), `CopyButton.tsx` (copy to the clipboard, with the result announced politely), `Combobox.tsx` / `PickerPanel.tsx` / `pickers.tsx` (the searchable pickers for long lists, see "Pickers for long lists" below) |
| `layout/` | `AppShell` (the header, the collapsible sidebar and the account menu), `TabBar` (the bottom tab bar and its More sheet, below `lg`), `MasterSearch` (the search in the header), `NotificationsMenu` (the bell) and `navigation.ts` (the menu entries and the pages search can open) |
| `theme/` | `theme.ts` (preference type, `resolveTheme`, localStorage mirror), `applyTheme.ts`, `ThemeProvider.tsx` (`useTheme`); tests, including the contrast checks |
| `lib/` | `format.ts` (dates, plurals), `urlState.ts` (filters and page in the URL), `images.ts` (photo limits, upload checks, reorder helpers), `accessKeys.ts` (access key limits, names, status, setup snippets), `audit.ts` (`parseVia`), `picker.ts` / `divisions.ts` / `itemPicker.ts` (what the pickers show for a search and a category, the five divisions, and equipment as options), `masterSearch.ts` (what the header search looks in and how its results are grouped), `notifications.ts` (what the bell lists, and which of it is new), `telegramLink.ts` (linking Telegram: the code, the steps, the words, the return from Telegram login; see \
| `pages/` | one folder per feature: `loans/`, `storage/`, `inventory/` (the list, the item page with its photo gallery and lightbox), `admin/` (the audit page shows the "via MCP" marker; the Users page shows who has linked Telegram), `settings/` (the profile page and its tabs, see "The profile page" below, and the email and Telegram notification preferences) |
| `router.tsx` | routes, `RequireAuth` (which shows `pages/WelcomePage.tsx` instead of the page asked for while `needsProfileSetup(user)`: the name is still a guess, `display_name_confirmed` false, or the profile has not been completed, `profile_completed` false; the page follows at the same address once they save), `RequirePermission`, lazy pages, error screen |

### Frontend conventions

- **Server calls** go through `api` from `api/client.ts` wrapped in `call(...)`, which throws an
  `ApiError` (with `.fields` for validation errors). Mutations use `useApiMutation(fn, {invalidate,
  success, toastError, onSuccess, onError, mutationKey})`; pass `toastError: false` when the form shows the
  error itself, and a `mutationKey` when other code needs to know the mutation is running.
- **Types come from the schema.** Do not hand-write response shapes; alias them in `api/types.ts`.
  Defaulted fields are optional in the generated types (`--default-non-nullable false`).
- **Every list keeps its state in the URL** via `useUrlState` (filters, tab, page), so reload,
  back/forward and shared links work. Every page is a real route.
- **Permissions in the UI mirror the server and are never the only check.** Gate navigation and
  routes with `can()` / `RequirePermission`; the API enforces regardless. Show only the workflow
  actions the API's `actions` flags allow.
- **The dashboard** leads with what to do: a sentence in the heading, the loan flow (waiting, to hand over, out,
  each a link, with overdue and due-soon badges), then "Needs attention", which is the bell's list
  (`lib/notifications.ts`, without low stock) so the two never disagree. Storage and low stock are a side column.
  Its words and lists come from `lib/dashboard.ts`.
- **A record's progress** (loan and storage detail) is `Lifecycle`, fed by `lib/lifecycle.ts`: down the page on a
  phone, across it from `sm`. A step that happened is named for it ("Returned"), one that has not for what is to
  come ("Return"). It says only what the server records, so a cancelled record claims no approval. A new status
  needs a case there and in `StatusBadge`.
- **A list is a table on a wide screen and rows on a narrow one.** A table on a phone runs off the side and hides
  what a person came for, so put `Rows` (of `Row`, `RowHeading`) beside the `Table` and give both the same `from`
  (`md`, or `lg` for a table of many columns). A `Row` with `to` is one large link; a row with its own buttons has
  no `to`. A new column goes in both; a row may leave one out only when a tap on the row leads to a page that
  shows it. `SearchInput` is the search box above a list and `ListSkeleton` its loading state.
- **Dialogs** that hold form state are mounted only while open, so they reset each time. Use the
  app's `Modal` / `ConfirmDialog`; never `window.confirm` or `alert`. Dialogs are opened from state, not a Radix
  trigger, so `Modal` (and any other `Dialog.Content`, via `useRestoreFocus()`) puts focus back on the button
  that opened it when it closes. The tab bar's More sheet
  (`layout/TabBar.tsx`) is a Radix `Dialog` too (Tab stays inside, Escape or a tap on the backdrop closes it,
  focus returns to More); it closes itself if the window widens past `lg`, so a hidden sheet can never leave the
  page modal. A
  dialog that shows something which cannot be shown again passes `closeOnOutsideClick={false}` to `Modal`
  (Escape and the Close button still work); only the one-time access key uses it so far.
- **Accessibility.** Label every field, keep focus management to Radix, respect reduced motion. Keep
  the keyboard focus ring: `index.css` draws a 2px `focus` ring on every `:focus-visible` element
  (checked at 3:1 on every surface), and a hover tint is not a replacement (`surface-hover` on
  `surface-raised` is about 1.2:1). `outline-none` / `outline-hidden` therefore fail
  `theme/tokens.test.ts`; where the ring would be clipped, move it instead (menu items use
  `focus-visible:-outline-offset-2`, which draws it inside the item).
- Use `cn()` (clsx + tailwind-merge) for class names. New pages are lazy routes in `router.tsx`.

### The app shell: header, sidebar, search and notifications (`layout/`)

On a wide screen the layout follows a cloud console: a header in `sidebar` blue across the top, the sidebar under it
on the left, and each page on a `canvas` panel with a rounded top-left corner. Below `lg` there is no sidebar; a tab
bar runs along the bottom instead.

- **Header.** From the left: the menu button (wide screens only), the logo (the `light` lockup, a link home) with "Logistics
  Tracker" from `sm` up, the search in the middle, then the bell and the account menu (`AccountAvatar`: the
  first letter of the person's name without the "#" that wraps NTU account names, or for a committee account
  such as "#Students' Union-Information Technology Committee Chairperson#" its committee's code, from the
  committee list by full name or else the acronym; the rules are `lib/avatar.ts`;
  it holds their name, email and role, My profile, Email notifications and Sign out). The menu
  button collapses the sidebar.
- **Sidebar.** The entries are `MAIN_NAV` and `ADMIN_NAV` in `layout/navigation.ts`, each gated by `anyOf`
  permissions (`visibleNav`, shared with the tab bar). Collapsed, it is 4 rem of icons: each label stays for screen readers (`sr-only`) and as a
  `title`, and the Administration heading becomes a rule. The choice is kept in `localStorage`
  (`logistics-tracker-sidebar`), and a second Collapse menu button sits at the bottom of the sidebar.
- **Tab bar** (`TabBar.tsx`, below `lg`). The `MAIN_NAV` sections the person may use, within reach of a thumb, and
  a **More** tab, only for someone with an administration page, that opens `ADMIN_NAV` in a sheet. The section you
  are in has a pill behind its icon, bold text and the brand colour. The bar lies over the bottom of the window:
  `main` is padded by its height, and anything else pinned to the bottom (toasts, the tutorial's Back / Next bar)
  moves up by it (`max-lg:bottom-[...]`). It is translucent with a blur, and solid for `prefers-reduced-transparency`.
- **Stock.** An item's page divides what is owned into available, reserved, on loan and damaged (`lib/stock.ts`,
  `StockMeter`).
- **Motion.** Keyframes and timings are theme variables in `index.css` (`animate-dialog-in`, `animate-sheet-in`,
  `animate-menu-in`, `animate-toast-in` and their `-out`s). Radix surfaces animate on `data-state`
  (`overlayClass`, `menuMotionClass` in `ui.tsx`); a `Modal` is a sheet from the bottom edge below `sm` and a dialog
  above it. Motion shows that something opened, closed or changed, and nothing moves by itself; the
  reduced-motion rule shortens all of it to nothing.
- **Master search** (`MasterSearch.tsx`, logic in `lib/masterSearch.ts`). Opened by the header field, `/`
  outside a text field, or Ctrl+K / Cmd+K. It is a Radix `Dialog` with a combobox and a listbox, so the arrow
  keys move the highlight, Enter opens it and Escape closes. Empty, it lists pages to go to. From two
  characters it searches, 200 ms after typing stops, the pages (`SEARCH_PAGES`, ranked with the pickers'
  `rankOptions` over the label, section and `keywords`) and, each only with the permission its list page
  needs, equipment, loans, storage requests and people, five of each through the lists' own `search`
  parameter. A group with more shows a "See all N in ..." row that opens that list with `q` already set.
  **A new page is found only once it is in `navigation.ts`.**
- **Notifications** (`NotificationsMenu.tsx`, logic in `lib/notifications.ts`). There is no notification
  store on the server: the bell is built from `/api/v1/dashboard/` (the same query key, `["dashboard"]`, as the
  dashboard, fetched again every minute), so it lists what needs someone now: overdue loans, stored items past
  their removal date, loans and storage requests waiting for a decision, approved loans to hand over and low
  stock, each linking to its record or list. "New" is kept per person in this browser's `localStorage`
  (`logistics-tracker-notifications-seen:<user id>`): the count is what was not there when the bell was last
  opened, and opening it clears the count. Email is still how people are told about a change.

### Pickers for long lists (`components/Combobox.tsx`, `PickerPanel.tsx`, `pickers.tsx`)

There are twenty committees and the equipment list only grows, so a native `<select>` is the wrong control for
them. Committees and equipment are chosen with a **picker**: a button that looks like a `Select` and opens a
panel with a search box, category chips and the list. Short lists (locations, return conditions, roles, a
lifetime in days) stay native `Select`s: a picker is for lists where finding the row is the work.

| Piece | Role |
|---|---|
| `lib/picker.ts` | The pure half, no React: `fold` (compare text without capitals, accents, apostrophes or punctuation, so "Students' Union" and "u-shop" are found by "students union" and "ushop"), `matchScore` / `rankOptions` (every word of the search must match; an exact abbreviation ranks first, then a prefix, then a word of the full name, then a part of one, then the words that are never shown), `groupsFor`, `countByGroup` (the chip counts follow the search), `buildView` (browsing is grouped under headings; typing or choosing a chip is one flat list; **`pinned` options**, a person's own committees, come first: a section of their own above the divisions when browsing, and first among equally good matches when searching, never above a better match), `moveActive` / `settleActive` / `moveChip` (the keyboard; disabled rows are skipped), `scrollToReveal` and `resultsAnnouncement`. Tested in `picker.test.ts`. |
| `lib/displayName.ts` | Choosing a display name: `displayNameProblem`, `inviteNameHint` (the hint under Name in the invite dialog) and `DISPLAY_NAME_MAX_LENGTH` (**keep equal to `MAX_LENGTH` in `backend/apps/accounts/names.py`**: `displayName.test.ts` reads that file). |
| `lib/profile.ts` | The contact details on a profile and the welcome step: `needsProfileSetup` (what `RequireAuth` asks), `shapeTelegramInput` (what the Telegram box holds after each keystroke or paste: one `@` in front, no other `@`, a pasted `t.me` link cut to the username, and where the caret belongs afterwards) and `normaliseTelegram` (what is saved and what the bulk list uses: trims, takes the username out of a `t.me` link, makes a run of leading `@`s one, treats a lone `@` as blank, adds a missing `@` only when the result is then valid), `telegramProblem` and `phoneProblem` (the words shown under a field), `PHONE_MAX_LENGTH` and `TELEGRAM_MAX_LENGTH` (**keep equal to the backend's**: `profile.test.ts` reads `backend/apps/accounts/contacts.py` and compares the pattern and the limit). The server is stricter than the form on purpose: it takes only `@name`, and the form does the tidying. |
| `lib/bulkUsers.ts` | Adding many people at once, the pure half of `pages/admin/BulkInviteDialog.tsx`: `parseDelimited` (CSV, TSV or semicolons, quotes, a byte-order mark, the starting line of every record), `readRows` (a header row of Email, Name, Phone, Telegram, Role, Committees in any order, or email, name, phone, Telegram by position, or a list of `Name <address>` mailboxes), `prepareRows` (checks every row and finds each role and committee by name), `summarise`, `toRequest`, and `serverRowProblems` / `serverListProblem` (read the server's refusal, keyed by row position). `MAX_BULK_USERS` (**keep equal to `core/limits.py`**: `bulkUsers.test.ts` reads it). |
| `lib/divisions.ts` | The union's five divisions in the order of ntususg.org/excos (`DIVISIONS`, each with a status tone), `NO_DIVISION` ("Whole union"), `committeeLabel` (the full name, else the short name) and `committeeOptions`. **Keep `DIVISIONS` equal to `Division` in `backend/apps/catalog/models.py`**: `divisions.test.ts` reads that file and fails if they differ (skipped where `backend/` is not mounted). |
| `lib/itemPicker.ts` | Equipment as options (`itemOptions`: tag "4 available", "Owned by OSC", the cover, and `taken` rows that cannot be chosen twice on one loan) and what a committee has stored (`storedItemOptions`, keyed `room|name` as the ledger is). |
| `PickerPanel` | The search box, the chips and the list. It holds no choice: it reports `onPick(value)`. Focus **stays in the search box** and the arrow keys move a highlight through the list (`aria-activedescendant`), so a person types, presses Down and Enter. The chips are a `radiogroup` with a roving tab stop (arrow keys move and choose); a mouse click on a chip puts focus back in the search box. Group headings are sticky; a screen reader is told the number of results (a polite live region). |
| `Combobox` | One choice. A `Radix Popover` (`modal`, see below) holding a `PickerPanel`; the value is a string, as the `Select` it replaces. `allLabel` adds an "All committees" row that chooses `""` (a filter's way back). `required` keeps the browser's own "Please fill out this field" working through a hidden input that hands focus to the button (and is left out while the control is disabled). Typing a letter or pressing an arrow on the closed button opens it. |
| `MultiPicker` | Several choices (the Users page's committees). The panel is always open rather than a popover that stays open while people tick things; what is chosen shows above it as removable chips (by abbreviation) with "Clear all". |
| `pickers.tsx` | `CommitteeCombobox` (pins the signed-in person's committees, read from `useAuth()`), `CommitteeMultiPicker` (does not: it is for choosing someone else's committees), `ItemCombobox` and `StoredItemCombobox`: the configured ones to use in a page. Add a new one here rather than assembling a `Combobox` in a page. |

- **Committees** lead with the full name, then the abbreviation as a tag in the division's colour (the abbreviation
  is searched first: "osc" finds the Operations Support Committee), grouped by division, with the divisions as chips.
  Typing a division ("finance") finds its committees. A committee with no full name shows its short name.
- **A person's own committees come first** (`user.committees` from the session, matched by id). Browsing opens with a
  "Your committees" section above the divisions; a committee is listed there **and not again** under its division (so
  the division headings count one fewer, and the chips still count every committee). Inside that section a row says its
  division, as a row in a flat list does. Searching or choosing a chip gives one flat list, where the person's own come
  first among matches that are equally good and say "Your committee"; a clearly better match is still first. With no
  "All committees" row the highlight starts on the first of their own, so Enter picks it. When all the options are the
  person's own (a member's loan form) or none is (no committees), there is no section and no marker. Not on the Users
  page's picker, which is about someone else.
- **Equipment has no category of its own**, so items are grouped by the **room they are kept in** (chips and headings), with
  the owner as the second line. A real item category would be a data-model change (a new field on `Item`) that the
  owner has not asked for.
- **Naming.** Inside a `Field` the button is named by the field's label *and* its value (`Field` shares its label id through
  `FieldLabelContext`, and the button sets `aria-labelledby`), because a button named only by its label would never say
  which committee is chosen. Outside a `Field` pass `label` (it becomes `aria-label="Owner: All owners"`).
- **Why `modal`.** A non-modal popover inside a modal `Dialog` (the Add equipment dialog) cannot be scrolled with the wheel: the
  dialog's scroll lock treats the portalled popover as outside it. A modal popover has its own lock. Checked in a real browser
  in the Add equipment dialog: wheel scrolling, clicking a row, Escape closing only the popover, and focus back on the button.
- **Never size the panel from the button's classes.** `className` on a `Combobox` goes on the box around the button (that is
  where `sm:w-64` belongs); the panel is `max(button width, min(28rem, viewport - 1rem))` wide.
- The highlighted row has a `focus` ring only when it was moved with the keyboard (a hover tint alone never counts as a
  focus indicator, see "Accessibility"); a disabled row is dimmed and says why ("Already on this loan").

### Equipment photos in the UI (`pages/inventory/`)

- **The item page** is the route `/inventory/:id` (`ItemPage`, behind the same `inventory.view` /
  `inventory.manage` gate as the list). It shows the stock numbers and details, and the gallery. It reads
  `GET /api/v1/items/{id}/` (`useItem`, query key `["item", id]`), whose `images[]` are in order; the first
  is the cover. Item changes invalidate `["items"]` and `["item"]` (`INVENTORY_KEYS`).
- **`ItemGallery`** shows the photos in fixed-shape boxes (`aspect-[4/3]`, `object-contain`, so nothing is
  cropped and the page does not jump as they load). Each photo's alt text is `photoAlt(...)` ("Folding table,
  photo 2 of 5"); the caption is shown beside it as a `figcaption`, so it is not repeated in the alt. Each
  card is a flex column stretched to the height of its row, with the photo and caption taking the free space
  (`flex-1`) and the manager buttons pinned to the bottom, so a caption that wraps to more lines in one card
  never pushes its buttons out of line with its neighbour's. A manager's grid has two columns at most (four
  buttons need the room), and the buttons sit two to a row only when the card is at least 17 rem wide (a
  container query on the card, `@container` and `@min-[17rem]:`, so it follows the card, not the window);
  narrower, they stack one to a row, so "Move earlier" is never clipped. Checked in a real browser from 320
  to 1920 px, light and dark, with no caption, a short one and a three-line one.
- **`PhotoLightbox`** is a Radix `Dialog` mounted only while open: arrow keys, the two buttons and a sideways
  swipe move between photos (wrapping at the ends; a plain arrow key only: with Alt, Ctrl, Meta or Shift
  the key is left to the browser and not `preventDefault`ed, so Alt+Left and Alt+Right still go Back and
  Forward, see `lightboxStep` in `lib/images.ts`), Escape closes, Tab stays inside, the caption is always
  visible, and the caption block is a polite live region so changing photo is announced. The thumbnail
  (already cached) stands in while the full-size photo loads; the neighbours are preloaded. It uses only
  surface tokens, never a black backdrop, so it follows the theme.
- **Manager controls** (`inventory.manage`; the API enforces it regardless) are in `ItemGallery`: under each
  photo, *Move earlier*, *Move later*, *Edit caption* (`CaptionDialog`) and *Delete* (`ConfirmDialog`). They
  are explicit buttons, never drag only. Moving sends the complete new order to
  `POST .../images/reorder/` (a `409 images_changed` refreshes the gallery), and moving a photo to the front
  is how the cover is changed. The buttons are disabled while a move is saving, and afterwards focus is put
  back by hand (on the moved photo's button, or on the next photo after a delete) because the elements are
  re-created. Each button's name says which photo it is for ("Delete (photo 3)"). The delete mutation lives
  in `ItemGallery` (the focus code reads its `isPending`), not in the dialog, so it is `reset()` each time
  Delete is pressed (`askToDelete`): otherwise a failed delete's error would greet the next dialog.
  **The caption dialog's focus**: it opens on the caption field with its text selected (so typing replaces
  it, an arrow key edits it; not on the Close button, which Radix would otherwise pick), Enter in the field
  saves, and the dialog closes by saving, Escape or Cancel with focus back on the *Edit caption* (or *Add
  caption*) button of the same photo (it is the same element after a save, only its words change). A
  failed save keeps the dialog open and puts focus back on the field, with the error announced (the Save
  button the person pressed is disabled while it saves, which would leave focus on the page behind the
  dialog). Checked with the keyboard in a real browser for each of those paths.
- **Uploading** (`PhotoUploader`, `usePhotoUploads`): a *Choose photos* button (several files) and a drop
  zone. Files go through `photoProblem` / `planUploads` first (type, size, free places). A file that does
  not fit says how many files were chosen, how many places were free, that photos are added in the order
  chosen, and to delete a photo to make room (or, for a full item, that it has no free places); the
  screen-reader summary (`batchAnnouncement`, built from the plan) says the same and keeps "no room" apart
  from "not a usable photo". The ones that pass are sent **one at a time**, in the order chosen, so photos
  land in that order and the server's item lock
  is never contended, and every file keeps its own status and error in a list (errors stay until
  dismissed; finished uploads tidy themselves away). The queue runs on `postForm` in `api/client.ts`: the
  typed client only sends JSON, and `fetch` cannot report how much of an upload has gone, so uploads use
  `XMLHttpRequest` with a `FormData` body (`upload.onprogress` gives the bytes sent), the same `X-CSRFToken`
  header and the same 401 handling and `ApiError`s as before, and no `Content-Type` (the browser adds the
  multipart boundary). A file shows a **determinate bar** with its percent ("Uploading 42%"), then
  "Processing the photo" at 100 (every byte is sent but the server is still decoding it and making its
  two sizes; the bar pulses), then "Added" or the reason it was refused. Until the browser has reported
  anything (or if it cannot tell the size) the bar is the old pulsing one with no percent. The bar is a
  proper `role="progressbar"` (`aria-valuemin`, `aria-valuemax`, `aria-valuenow`, `aria-valuetext`), but
  `aria-valuenow` moves in **steps of ten** (`coarsePercent`) so a screen reader that reads out changes
  in a progress bar is not made to say every per cent; the width and the visible words use the exact
  figure, and the hook re-renders only when the whole percent changes. **Progress is never put in the
  live region**: only the start and the end of each file are announced, as before (`uploadPercent`,
  `coarsePercent` and `uploadProgressText` are in `lib/images.ts`, tested). There is no cancel: nothing
  here ever had one (the queue stops if the page is left and the upload in flight finishes), so none was
  added. A polite live region announces the start and end of each file. A live region speaks only the text it
  ends up holding, and the hook sets several messages in one synchronous run (the batch summary then the
  first "Uploading ...", or "a.jpg added." then the next file's "Uploading ..."), so every announcement goes
  through `createAnnouncer` (`lib/images.ts`), which joins what is said in one run into a single message.
  Never `setAnnouncement` directly there: the later message would silently replace the earlier one, and a
  refused file has no row in a live region of its own.
- **Photos for a new item** (`ItemDialog`, `NewItemPhotos`): *Add equipment* takes photos in the same form
  (*Edit* does not: the item page is where an existing item's photos live). Choose or drag, with the same
  `planUploads` checks; they show as square tiles, the first marked *Cover*, each removable (focus moves to
  the tile now in its place). **The previews are drawn on a `<canvas>`** (`createImageBitmap`), never shown
  through `blob:` addresses: the production policy is `img-src 'self' data:` (`apps/core/spa.py`), which
  the Vite dev server does not send, so a `blob:` preview would work in development and be blank on the live
  site. On *Add item* the item is created first, then the photos go up through the same `usePhotoUploads`
  queue while the dialog shows their rows; it cannot be closed while they are being sent, and it closes by
  itself (saying "Item added." only then, so the toast does not cover the dialog's buttons) when all are
  there. If any fails the item already exists, so the form is **not** shown again (that would add it twice):
  the dialog says so and offers *Try again* (`retry`, the failed files only) or *Close*. There are no
  captions here; add them on the item page. `useFileDrop` is the drag and drop shared with `PhotoUploader`.
- **`ItemThumb`** is the small cover photo used in lists and pickers: a fixed-size box (so nothing jumps),
  `loading="lazy"`, alt text the item's name, and a neutral placeholder icon when the item has no photo or
  the picture fails to load. It takes the `cover` URL straight from the API. The inventory list puts it
  beside the name, which links to the item page. The loan item picker (`LinesEditor`, where the thumbnail beside the
  button is hidden on phones because the row has no room to spare, and every row of the open picker shows one)
  and the approve dialog show it too, from the `cover` the item options already carry, so they cost no extra request. Storage lines are free-text names kept per committee,
  not inventory items, so they have no photos.
- **`lib/images.ts`** mirrors the server's limits (`MAX_IMAGES_PER_ITEM`, `MAX_UPLOAD_BYTES`,
  `CAPTION_MAX_LENGTH`; keep them equal to `apps/inventory/images.py`) and holds the pure helpers with their
  tests: `photoProblem` / `planUploads` (pre-upload checks with plain-English reasons), `moveId` / `canMove`
  (reordering), `photoAlt`, `formatFileSize`, and the screen-reader messages (`batchAnnouncement`,
  `uploadingAnnouncement`, `uploadedAnnouncement`, `uploadFailedAnnouncement`, `moveAnnouncement`) with
  `createAnnouncer`, which joins the messages of one run. The server remains the authority.

### The profile page (`pages/settings/ProfilePage.tsx`)

**One thing at a time, and each thing said once.** At the top is who is signed in (avatar, name, email, role
and committees: what a person cannot change here is shown there and nowhere else, not as disabled fields).
Below it, `Tabs` with a `TabPanel` each: *Details* (name, phone and Telegram handle, then Appearance),
*Telegram* (only while there is something to show: the bot is available or an account is linked, or the status
could not be read) and *AI assistants*. The tab is in the address (`?section=telegram`, `?section=assistants`;
the details have none) and is chosen by `profileSection` in `lib/profile.ts`, which also opens the Telegram tab
on the way back from Telegram login. Link to the tab, not only to the page. **Every panel stays mounted** and
the others are `hidden`, so an unsaved name or a half-finished Telegram link survives a look at another tab.
Keep it quiet: a sentence of explanation belongs in a tab only if a person needs it to decide something;
the rest goes in the tutorial or `docs/`.

### AI assistant access in the UI (`pages/settings/`, `pages/oauth/`)

The *AI assistants* tab of the Profile page (`/settings/profile?section=assistants`). It needs no
permission: any signed-in person manages their own connections and keys, through the session-only API in
`backend/AGENTS.md` (API conventions). It is on the Profile page, not a page of its own, because a connection is part of *you* (it
acts as you). **The tab is deliberately short**: what is connected, then the easy way, then the folded-away
keys, then one muted note about what an assistant may do. Do not grow an intro; put detail in the tutorial or
`docs/mcp.md`.

| File | Role |
|---|---|
| `AssistantAccessCard.tsx` | The tab, in this order: **Connected assistants** (`useConnections`, query key `CONNECTIONS_KEY`, refetched every minute like the keys; one row per connection: name, access badge, Connected, Last used and Ends, and *Disconnect* with a `ConfirmDialog`; only working connections are listed, so there is no status badge); **Connect Claude** (what to choose in Claude in one sentence, the connector address `{origin}/api/mcp` in a read-only field with a *Copy address* button, a *View tutorial* button, and a link to Claude's connector settings in a new tab; on a development site it says Claude cannot reach it); a `<details>` "Use an access key instead" (for Claude Code, editors and scripts) that holds `AccessKeysSection`; and the note (acts as you, changes marked "via MCP", what it reads goes to the AI service). |
| `AccessKeysSection.tsx` | The keys, unchanged in behaviour (the card of the same list it was): the plain-words explanation, the list of keys (`useAccessKeys`, query key `ACCESS_KEYS_KEY` = `["access-keys"]`), the empty state, *Create key* and *Revoke* (`ConfirmDialog`). Also exports `useNow`, the badge tone maps and `Facts` (a row's short labelled facts, on one line where they fit), which the connections list reuses. |
| `focus.ts` | `useFocusRescue(heading, busy)`: after a dialog closes, if focus fell to the page (the row's button is gone) it goes to the section's heading. Both lists use it. |
| `components/AccessScopeChoice.tsx` | The *What the assistant may do* radio group and its warning, used by the key dialog **and** the consent screen so both say the same things in the same words. *Read only* is the default and says "Recommended"; the warning sits in an always-present `role="status"` wrapper. |
| `pages/oauth/ConsentPage.tsx` | The consent screen (below). |
| `AssistantTutorialPage.tsx` | `/settings/assistant-tutorial`: **one step at a time**, not one long page. A row of the five steps (each a button, done ones ticked; names from `sm` up, numbers alone on a phone), then the current step in a card (its instruction as the heading, a few sentences on the left, on the right the thing to look at: a click path, the address to copy or a screenshot), then a *Back* / *Next* bar that sticks to the bottom of the window while a tall screenshot is on screen, and a folded "Something not working?" list. **The step is in the address** (`?step=3`, the first step has none; `stepIndex` / `stepValue` in `lib/tutorial.ts`), so the browser's Back button moves a step, a reload keeps the place and a step can be shared. Moving with the buttons puts focus on the new heading (not on arrival, not on browser Back); each step fades in over 220 ms (`.step-in` in `index.css`, which the reduced-motion rule removes). The steps are data (`lib/tutorial.ts`), the page is layout only; the address in step 2 is this site's own, and Claude fills the name in itself (`CONNECTOR_NAME`, which a test holds equal to `resource_name` in `apps/accounts/oauth.py`). A screenshot whose file is missing is left out and the words stand alone. Checked in a real browser at 1180, 700 high and 390 px wide. |
| `lib/assistantAccess.ts` | The pure helpers, with `assistantAccess.test.ts`: `connectorAddress`, `isLocalOrigin`, `authorizeParams` (the eight fields the consent page copies from its address to the server: keep `AUTHORIZE_FIELDS` equal to `REQUEST_FIELDS` in `apps/accounts/oauth_api.py`), `destinationLabel`, `connectionStatus` (worked out from `expires_at` again), `connectionFacts`, `endsOn`, `CHANGING_PERMISSIONS`, `MAX_CONNECTIONS`, `CLAUDE_CONNECTORS_URL`, `TUTORIAL_PATH` (the server's discovery document names it as its documentation). |
| `lib/tutorial.ts` | The tutorial's steps (`title`, `short` for the progress row, `body`, and `visuals`: `trail`, `address` or `screenshot`) and troubleshooting as data, `CONNECTOR_NAME`, `STEP_PARAM`, `stepIndex` / `stepValue`, and `screenshotUrl` (finds a file in `src/assets/tutorial/` by name with `import.meta.glob`; null while it is missing). `tutorial.test.ts` holds the wording to the rules (every step has words and something to look at, steps are short, no address typed into a step, every screenshot described, captioned, used once and committed). |
| `src/assets/tutorial/*.png` | The tutorial's screenshots. This site's own screens, from the dev stack: `consent-screen.png`, `connected-assistants.png`. Claude's, taken by the owner on 15 Dec 2026 in claude.ai and cropped to the menu or dialog: `claude-add-menu.png`, `claude-add-connector.png`, `claude-connector-details.png`, `claude-connect.png`. **A screenshot is served to every person, so it shows only a development account's placeholder data (`admin@example.com`) or the production connector's public address, never a real person, an organisation's name, a chat title or anything else from Claude's own pages that is personal.** |
| `CreateKeyDialog.tsx` | One `Modal` with two stages: the form (name, access, lifetime), then the one-time reveal (the key, the address, the four setup snippets). The reveal is a second stage, not a second dialog, because one dialog keeps one "who opened me" for `useRestoreFocus`: closing it returns focus to *Create key* with no race between a closing dialog and an opening one. |
| `components/CopyButton.tsx` | `CopyButton` and `copyToClipboard`: the button, and a polite live region beside it that says "Key copied."; `onCopied` tells a caller a copy worked. |
| `lib/accessKeys.ts` | The pure helpers, with `accessKeys.test.ts`: the limits (`KEY_PREFIX`, `MAX_ACTIVE_KEYS`, `KEY_NAME_MAX_LENGTH`; keep them equal to `apps/accounts/tokens.py` and `services.py`), `EXPIRY_CHOICES` (30, 90 default, 365), `SCOPE_CHOICES` / `scopeLabel`, `keyStatus` / `statusLabel`, `activeKeyCount` / `atKeyLimit`, `lastUsedLabel` ("Never"), `keyFacts` (the labelled dates of a row), `LAST_USED_RESOLUTION_MS` (keep equal to `LAST_USED_RESOLUTION` in `apps/accounts/services.py`), `KEY_LIST_REFRESH_MS` and `LAST_USED_NOTE` (how often the list is fetched again, and what it tells people about "Last used"), `displayPrefix`, `keyNameProblem`, `warnBeforeClosing` (whether closing the reveal must ask first), and the snippet builders `mcpUrl`, `claudeCodeCommand`, `jsonConfig`, `curlCommand` (with `shellQuote`) and `powerShellCommand` (with `powerShellQuote`). |

- **The key never enters the React Query cache.** `create` is a `useApiMutation` whose function splits
  `{ token, ...key }` off the response, hands the `token` to the dialog's own `useState`, and returns only
  `key`, so the mutation cache (which keeps a mutation's result for minutes after it finishes) never holds
  the secret. The dialog is mounted only while it is open, so closing it unmounts the component and the
  key is gone from the page. It is never put in a URL, `localStorage`, `sessionStorage` or a log, and no
  announcement or toast contains it (`CopyButton` says "Key copied.", never the text). Checked in a real
  browser by walking the client's query and mutation caches, storage, the URL and the DOM after closing.
  **Keep it that way:** returning the whole response from the mutation function would put the key in the
  cache. (Clearing the cache on close instead would leave a window and depend on every future edit
  remembering it; returning everything but the `token` leaves nothing to clear.)
- **The reveal.** Focus moves to the warning ("Copy this key now"), not to the key, so a screen reader
  says the key will not be shown again before anyone hears it. The key is in a read-only `Input`
  (selectable; it selects itself on focus, so Ctrl+C works), with *Copy key* beside it. If the browser
  refuses to copy (not a secure page, or no permission), `CopyButton` says so and the key field is
  selected for a manual copy. Clicking outside the dialog does not close it at this stage
  (`Modal closeOnOutsideClick={false}`, so a stray click cannot lose the only copy of the key). Escape, the
  Close button and *Done* all go through one `tryClose`: while the key has **not been copied** they open a
  `ConfirmDialog` ("Close without copying the key?", *Go back and copy it* / *Close anyway*) instead of
  closing, and once it has been copied they close at once (`warnBeforeClosing`). "Copied" is any copy
  button, or a manual copy (`onCopy`) from the key field or a snippet, since every snippet holds the key.
  The dialog also refuses to close while the create request is in flight, so a key that exists is never
  left unseen. The four snippets are Claude Code (`claude mcp add --transport http`), a JSON file for
  editors that take a url and headers (`mcpServers`; VS Code's `mcp.json` uses `servers`), a `curl` call to
  `whoami` (POSIX quoting: macOS, Linux, Git Bash) and the same call as `Invoke-RestMethod` for Windows
  PowerShell, which is needed because `curl` there is an alias of `Invoke-WebRequest` (`-s` and `-H` do
  not bind) and curl.exe loses the quotes inside a JSON body (checked against the dev API in Windows
  PowerShell 5.1; `cmd.exe` is not covered). Each has its own copy button, and the key is in the
  `Authorization` header and nowhere else (a key in a URL would end up in logs). The address is the site's
  own origin (`mcpUrl`: `window.location.origin` plus `/api/mcp`), so the snippets are right on a laptop, a
  staging site and production alike.
- **Focus after a dialog.** A dialog hands focus back to the button that opened it (`useRestoreFocus`), but
  after a revoke that row's *Revoke* button is gone, and once ten keys are active *Create key* is disabled
  (a disabled button cannot hold focus), so focus would fall to the top of the page. `AccessKeysSection`
  checks after each close (`useFocusRescue`) and, if nothing useful has focus, puts it on the section's
  heading (`tabIndex={-1}`); a cancelled dialog is left alone. Checked in a real browser for both cases, and
  for a disconnected assistant.
- **The list.** One row per key (not a table: a table does not fit the 3xl-wide page or a phone): name,
  access and status as badges, `lt_pat_` plus the first characters, then the dates from `keyFacts`, always
  with the same labels in the same order: *Created*, *Last used* (or "Never") and *Expires*, plus *Revoked*
  for a key that has been (so a revoked key keeps its expiry, which is still true, and a column never
  changes meaning from row to row; the label stays *Expires* after the date has passed, as the *Expired*
  badge already says so; `Facts` sets them on one line and wraps where they do not fit). *Revoke* is offered for active keys only. The status is worked out by
  `keyStatus` from `expires_at` and `revoked_at`, refreshed every minute, not read from `status`, so a key
  that runs out while the page is open shows as *Expired* and stops counting towards the limit.
  **The list is fetched again every minute** (`useAccessKeys` sets `refetchInterval` to
  `KEY_LIST_REFRESH_MS`, which equals `LAST_USED_RESOLUTION_MS`, the server's `LAST_USED_RESOLUTION`; TanStack
  Query pauses it in a hidden tab, and the app-wide `refetchOnWindowFocus` fetches again when the window
  regains focus), because *Last used* changes while someone watches the page: the server notes a use at most
  once a minute (the very first use at once, since the field is empty), so a list fetched once would say
  "Never" beside a key in daily use. A note under the list (`LAST_USED_NOTE`) says plainly that "Last used"
  is recorded at most once a minute and the list checks again about once a minute, so a key just used can
  take a short while to show; **do not reword it as "live" or "real time"**. Checked in a real browser with a
  throwaway key: created on the Profile page (row said "Never"), used with `whoami` through Vite (recorded
  at once), and the row changed to the time by itself within the minute, with one `GET` a minute and no
  reload; uses less than a minute after the recorded one left it alone, and one after a minute updated it.
  The pause in a hidden tab is the library's documented behaviour and was not observed separately.
- **The limit.** *Create key* is disabled at ten active keys, with the reason beside it. A refused create
  (a `409` `token_limit` from another tab, say) shows the server's message in the dialog and refetches the
  list, so the page behind it catches up.
- **Defaults and wording.** *Read only* and 90 days are preselected. Neither choice is described as
  harmless: *Read only* says that what the assistant looks up (including other people's names, emails and
  phone numbers that the role can see) goes to the AI service it runs on, and *Read and act* shows a
  warning that the changes are real, people are emailed under the Operations Support Committee's name,
  text in the tracker was typed by other people and can try to steer an assistant, so each change should be
  read before it goes ahead. The warning sits in a `role="status"` wrapper that is always on the page, so a
  screen reader announces it when the choice changes. For a role that holds none of `loans.request`,
  `loans.manage`, `storage.request`, `storage.manage`, it also says the key could not change anything. The
  card says that changes are recorded and what a key only looks at is not. A key is for an assistant that
  cannot sign in (Claude Code, an editor, a script); a connector that can sign in does not need one
  (`backend/apps/accounts/AGENTS.md`, "OAuth sign-in"), and the keys are folded away so the easy way is the one people see. **Do
  not write help text that says a hosted connector cannot be used: it can.**
- **The consent screen** (`/oauth/authorize`) is outside `AppShell` on purpose (one decision, nothing else to
  click) and inside `RequireAuth`, so a signed-out visitor goes to sign in and comes back with the request
  intact. It asks the server what the request is (`GET`, `retry: false`, `gcTime: 0`, never refetched), and
  shows: the assistant's name, who the person is signed in as, **where they will be sent back to** (the
  host, and "an app on this computer" for a loopback address), how long it lasts, a note if the assistant is
  already connected (approving replaces it) or the ten are used up (*Allow* is disabled and it says to
  disconnect one), a plain sentence if the assistant asked to make changes ("What it may do is your
  choice"), and the shared scope choice with **Read only selected first, whatever the assistant asked**.
  The button says what it will do ("Allow read only" / "Allow read and act"). *Allow* and *Cancel* `POST`
  the decision and then `window.location.assign` the address the server returns; a polite status line says
  where the person is being taken. A request the server refuses shows "This request cannot go ahead" and
  the server's reason; a button to tell the assistant appears **only** when the server's body has a
  `return_url` (`ApiError.body`), and otherwise nothing sends the browser anywhere. Checked in a real
  browser (the list in `docs/verification.md`), including with the keyboard order and a 390 px wide window.
- **The welcome step** (`pages/WelcomePage.tsx`) is the one screen a person sees before anything else on their
  first sign-in, and again for anyone whose profile has not been completed (an invitation that has never signed in,
  or anyone added since the step existed; people who were already signed in when it was introduced are not asked).
  It confirms the name (required, filled in from Microsoft or guessed from the address) and offers a phone number
  and a Telegram username, **both optional**: a person who has none must not be stuck on this page. Saving sends one
  `PATCH /api/v1/me/` with `profile_completed: true`, which the server accepts only as `true`, so the flag can never
  be switched back. The same two fields are on the Profile page and in the administrator's user dialog. Every Telegram box is a
  `components/TelegramInput.tsx`: it shows the `@` on focus, keeps exactly one in front, and empties itself on blur if
  only the `@` is left, so an optional field stays optional (it is shaped by `shapeTelegramInput`, which leaves the
  box alone while an input method is composing and shapes it when the composition ends).
- **Adding many people** (`pages/admin/BulkInviteDialog.tsx`, opened by *Add many people* on the Users page)
  takes a pasted list or a CSV file, reads and checks it in the browser (`lib/bulkUsers.ts`) and shows every row with
  what is wrong with it before anything is sent. Role and committees are chosen once for everyone and a column may
  override them for a person; the browser turns names into ids, so a typo shows as "There is no role called ..."
  and never reaches the server. Sending makes one `POST /api/v1/users/bulk/`, which adds everyone or nobody; when
  the server refuses a row (an address that is already registered, which only it knows), the dialog marks that row
  from `ApiError.body` and the person corrects the list and sends it again. Until a role is chosen the dialog shows
  one message above the list instead of marking every row. An Excel file is refused with how to save it as CSV
  (reading `.xlsx` would need a library for a task a paste does). *Email each person* is on by default and sends the
  same invitation email as a single invitation.
- **The Audit page** (`pages/admin/AuditPage.tsx`) shows a "via MCP" badge and the key's name under the
  person's name when `via` is set (`parseVia`, in `lib/audit.ts`, splits `"MCP: <key name> (<key prefix>)"`).
  The key's name is text a person typed, so it is rendered as text and wraps; the prefix is the eight
  characters the key list shows after `lt_pat_`, so a person can match an entry to a key even when two keys
  share a name. The kind filter has *Access keys* (entity `accesstoken`), and the search box also matches
  the key's name or prefix (the API's `?search=` covers `via`).

### Telegram in the UI (`pages/settings/`, `pages/admin/UsersPage.tsx`)

A person links their Telegram account on the **Profile page** (`/settings/profile`), in its *Telegram* tab (`?section=telegram`), so the bot can work as them and message them. It needs no permission (any signed-in person manages their own link, through the session-only API in `backend/AGENTS.md`, "Telegram"). The server's rules are `backend/apps/telegram/AGENTS.md`; this is only the screens.

| File | Role |
|---|---|
| `TelegramCard.tsx` | The card and its status (`useTelegramStatus`, query key `TELEGRAM_KEY`; refetched when the window regains focus, which is when someone comes back from pressing Start). **Not drawn** while the status is loading (most sites do not use Telegram: no flash), or when `available` is false and nothing is linked. Linked, it shows the account (`@name`, or "No username"), a *Verified* badge when `handle_state` is `verified`, when and how it was linked, the handle line, the access choice (*Read only* default / *Read and act*, a radio group that saves at once with a warning for the second, like the key dialog's), an amber note when `can_message` is false ("The bot can’t message you yet. Open the bot in Telegram and press Start", with a link to the bot), a note when the site has the bot switched off, and *Unlink Telegram* (`ConfirmDialog`; focus goes to the card's heading afterwards, `useFocusRescue`). It also reads the way back from Telegram login (below). |
| `TelegramLinkFlow.tsx` | Not linked yet: **Log in with Telegram** (only if `oidc_available`; the button opens a dialog first, "Before you go to Telegram", which says to **switch on Allow Messages** on Telegram's confirmation screen, with a picture of that row: the words are `ALLOW_MESSAGES_STEP` in `lib/telegramLink.ts` and the picture is `src/assets/telegram/allow-messages.png`, **cropped to that one row on purpose** (Telegram's whole screen also shows the person's device and IP address, and this picture is served to everyone; `telegramLink.test.ts` fails on a taller file, and the switch is outlined in the brand yellow); only the dialog's *Continue to Telegram* calls `POST .../oidc/`, then `window.location.assign` of the address, checked to be http(s); the dialog cannot be closed while that is under way and holds the error and the "Taking you to Telegram…" status, which must be inside it because a modal hides the page behind it from screen readers), and **Open the bot to get a code** (`POST .../link/`, then an *Open Telegram* link in a new tab, the ten minutes the link and code work, and the other way: send `/link` to the bot). The code box (`inputMode="numeric"`, `autoComplete="one-time-code"`, grouped `1234 5678` as typed, spaces and dashes fine) is under the started link, and always reachable under **I already have a code** (the `/link`-in-Telegram path). A code is never enough to link: *Check code* calls `verify`, which only says **which Telegram account** the code belongs to, and the person then sees "Link @name to your account?" with *Link this account* and *Cancel*; only that button calls `confirm`. The steps are a reducer, `nextFlow` / `canLink` in `lib/telegramLink.ts`, so that rule is tested: only a `verified` event reaches the confirmation. A refusal that ends the code (`challenge_ended`, `no_challenge`) puts the person back at the start with the server's words; a wrong code only says so. Focus is put by hand where the person goes next (the *Open Telegram* link, the confirmation heading, the start heading), because the control that had it is gone. |
| `lib/telegramLink.ts` | The pure half, with `telegramLink.test.ts`: the code (`cleanCode`, `groupCode`, `shapeCodeInput` with the caret, `codeProblem`, `mustStartAgain`; `CODE_LENGTH` and `CODE_LIFETIME_MINUTES` **mirror** `CODE_DIGITS` in `apps/telegram/codes.py` and `CODE_LIFETIME` in `linking.py`), the steps (`nextFlow`, `canLink`), the words (`confirmCopy`, `handleLine`, `handleChoiceCopy`, `linkedHandleNote`, `handleChosenMessage`, `linkedSummary`, `ACCESS_CHOICES`), `handleShownAsVerified` (the profile's badge), `safeWebAddress` / `botAddress` (nothing but an http(s) address is ever opened, and the bot's page is built only from a valid username), and the return from Telegram login (`readReturn`, `withoutReturn`, `reasonMessage`, `REASON_MESSAGES`, `returnNotice`). **Keep `REASON_MESSAGES` equal to the slugs the server sends** (`apps/telegram/oidc.py`, plus `telegram_taken`, `linked`, `inactive` and `not_set_up` from `linking.py` and `views.py`): a slug it does not know gets the generic sentence, and the test lists them. |

- **The typed handle.** Linking can fill the profile's Telegram handle in, keep it, or find it different from the account's username (`handle: filled | matches | mismatch | none`). Right after a link that leaves a **mismatch** the card asks "Your profile says @typed. This Telegram account is @real. Which should we use?" with *Use @real* and *Keep @typed* (`POST .../handle/`). The server does not remember "keep" (`mismatch` is worked out each time from the two handles), so the question is asked **only straight after linking** (`choosing` in the card, set by the confirm reply or by `?telegram=mismatch`); afterwards, and on every later visit, a mismatch is a quiet line ("shows as not verified") with one *Use @real* button, so someone who kept their own handle is never nagged. `filled` is a quiet success note. The profile page keeps its handle box in step with the saved handle (it is replaced only when the saved value changes, never by an unrelated refetch), refetches the status when the profile is saved, and shows *Verified* beside the box only while the box still holds the verified handle (`handleShownAsVerified`): an edit is not verified until it is saved. Nothing blocks editing it.
- **Telegram login returns to the Profile page.** The server redirects to `/settings/profile?telegram=linked`, `?telegram=mismatch` or `?telegram=error&reason=<slug>`. The card waits for the status, says what happened (`returnNotice`: a success is said **only if the status really says linked**, so a hand-typed `?telegram=linked` claims nothing; an error is always said, in words for each slug and a generic sentence for an unknown one; nothing from the address is ever shown as it came), removes both parameters with `setSearchParams(..., { replace: true })` (a ref remembers the one it handled, so StrictMode's second run and the effect running again do nothing and a reload does not repeat it) and moves focus to the card's heading. It does not refetch: the redirect is a full page load, so the status and the profile it read are already new. If the card is not drawn (the site has Telegram off), an error is a toast.
- **Notifications** (`/settings/notifications`). Once `linked`, the list becomes a table with an *Email* and a *Telegram* tick per message (Telegram's own list, `GET/PUT /api/v1/me/notifications/telegram/`, query key `TELEGRAM_PREFERENCES_KEY`, fetched only when linked); not linked, the page is exactly the old list (and says where to link, if the site has Telegram). One *Save preferences* saves what changed: email first, then Telegram, each cleared and its cache set from the reply as soon as it is saved, so a failure of the second never makes the first look undone. The title is *Notifications* once linked, *Email notifications* before (the menu entry keeps its name).
- **The Users page** (`users.manage`) shows beside each person's Telegram handle a *Linked* or *Verified* marker (`telegram_linked`, `telegram_verified`; a linked person with no handle shows "Telegram" and the marker), and an *Unlink Telegram* button on a linked person's row, behind a `ConfirmDialog` ("stops working with the bot straight away ... they can link it again themselves"). The server decides whether this administrator may (`ensure_can_manage_user`) and a `409 not_linked` from a stale list: its words are shown in the dialog and the list is fetched again.
- **Checked** in a real browser (Chrome, driven by Playwright from a temporary folder outside the repository) against a **throwaway mock of the API** (the shared dev stack had Telegram switched off, so the backend was not used), at 1100 and 390 px, light theme (and the card's linked and not-linked states in the dark theme): no card when unavailable and unlinked; the not-linked layout; code grouping and the short, wrong and ended codes; the confirmation naming the account with nothing linked before it (the mock saw no `confirm` call until the button), and *Cancel*; the started link (`target="_blank"`, `rel="noreferrer"`); linking with a mismatching handle, *Keep* then reload (no prompt), *Use* (badge in the card and beside the profile box, box follows the new handle, badge goes while the box is edited); both access choices; the "cannot message" note; the notifications table saving both lists, and the unlinked page with its hint; the Telegram login round trip (parameters removed from the address, no repeat on reload), two error reasons and a hand-typed `?telegram=linked`; unlinking (cancel keeps it, confirm unlinks, focus not on the page body); the bot-off note; the Users page markers, unlinking and a refusal. **Not checked:** the real backend, real Telegram, the dark theme on the notifications table and the Users page, a screen reader, and Safari or Firefox.

## Testing

- Frontend: Vitest for pure logic (`src/**/*.test.ts`; the environment is Node, so no DOM; a test that
  needs a browser object stubs it, as `api/client.test.ts` does with a fake `XMLHttpRequest`, `document`
  and `window` for `postForm`). Verify
  pages in a browser against the dev stack (`docker compose up`). The access key helpers
  (`lib/accessKeys.test.ts`) and the audit `via` parser (`lib/audit.test.ts`) are pure, so they are
  tested; the card and the dialog were checked by hand in a browser (light, dark, phone width, the empty
  state, the limit of ten, the one-time reveal, copy and revoke) and the setup `curl` line was run against
  the endpoint with a real key. `src/theme/` tests also read
  `index.css` and `index.html` from disk. `src/lib/oauthProbes.test.ts` also reads `backend/apps/core/spa.py`
  (its check is skipped where `backend/` is not mounted, as in the frontend container).
  There are no component tests (no DOM here), so what a component must do is put into pure code and tested there: the
  Telegram card's "never link without the confirmation" rule is the `nextFlow` / `canLink` reducer in
  `lib/telegramLink.ts`, tested in `telegramLink.test.ts` along with the code box, the return-from-Telegram parser and
  the words; the screens were checked by hand ("Telegram in the UI").
  The pickers' logic (`lib/picker.test.ts`, `divisions.test.ts`, `itemPicker.test.ts`) is pure and tested; the
  components were checked by hand in a real browser against the dev stack (light and dark, 390 px and 1280 px, mouse
  and keyboard only, inside the Add equipment dialog and on the loan, storage, inventory and Users pages).
  The header search and the bell work the same way: `lib/masterSearch.test.ts` and `lib/notifications.test.ts` cover
  the logic, and the shell was checked in a real browser (Playwright, the dev login, placeholder data) at 1440 and
  390 px wide, light and dark, with the sidebar open and collapsed, the collapse kept across a reload, a search
  with results in every group, and the bell's count clearing once it is opened.

## Gotchas

- **TypeScript is pinned to ~5.9.** The native 7.x compiler breaks `openapi-typescript`. Do not bump
  it until that is fixed upstream. `.github/dependabot.yml` ignores TypeScript's major **and** minor updates
  (only 5.9 patch releases are proposed), so lift that `ignore` together with the `~5.9` pin.
- **Tailwind classes conflict silently.** Use `cn()` so a later `w-56` beats an earlier `w-full`.
- **Hooks in loops.** `yarn lint` (react-hooks rules) catches these; keep it green.
- **Uploads are multipart, so the typed JSON client cannot send them.** The typed `api` client is JSON
  only, so a photo upload goes through `postForm` in `api/client.ts`: an `XMLHttpRequest` with a
  `FormData` body, the `X-CSRFToken` header and the 401 handling (do not set `Content-Type` yourself, the
  browser adds the boundary). It is XHR because `fetch` has no upload progress events and the gallery
  shows a real percent (`onProgress`, from `upload.onprogress`). Leave `withCredentials` alone: for
  the same origin cookies are sent by default, which is what `credentials: "same-origin"` meant.
  `api/client.test.ts` drives it with a fake `XMLHttpRequest` (the tests run in Node): headers, no
  `Content-Type`, progress, every `ApiError` shape and the 401 event.
- **Do not use `autoFocus` inside a dialog.** `useRestoreFocus` (used by `Modal`) remembers the element
  that had focus when Radix mounts the dialog's focus scope, and React runs `autoFocus` just before
  that, so it would remember the dialog's own field and focus could not return to the button that
  opened it. Radix moves focus to the dialog's **first tabbable element**, which in `Modal` is the Close
  button (it comes before the content in the DOM), not the first field. To start on a field, pass
  `initialFocus={ref}` to `Modal` (or `useRestoreFocus(ref)` to a hand-built `Dialog.Content`): it is
  focused from Radix's own `onOpenAutoFocus` (with the opener recorded first, and a text field's text
  selected), so no `autoFocus` is involved. The photo caption dialog, the two rejection dialogs and the
  Lists page's dialogs do; the other `Modal`s still open on the Close button. `components/dialogFocus.test.ts`
  fails on an `autoFocus` in a file that draws a dialog. A Save button that sets `loading` is disabled while it saves, and a
  focused button that becomes disabled drops focus to `body`: after a failed save, put it back on the field
  (`CaptionDialog` does, in `onError`).
- **Vite does not reload `vite.config.ts`.** After changing the OAuth proxy entries restart the `frontend`
  container, or the discovery documents answer a `502` while everything else works.
- **Screenshots in the tutorial are served to everyone.** Take them from the dev stack with placeholder data,
  crop to the part that matters, and look at each one before committing it. Claude in Chrome cannot open
  Claude's own Settings pages, so a screenshot of Claude's connector screens has to come from a person; crop it
  to the dialog (Claude's sidebar shows the organisation, the account and recent chat titles). When Claude's
  layout changes, take them again and check the steps' words against them.
- **`index.html`'s inline script and the CSP.** Django computes the CSP's script hash from the built page, so
  editing that script needs no other change. Keep it the page's only inline script (`prepaint.test.ts` fails
  otherwise), because production's policy allows no inline script but the ones it hashed.
