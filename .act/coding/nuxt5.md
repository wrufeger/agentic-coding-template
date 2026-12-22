# Coding rules — Nuxt 5

summary: nightly channel, modules, Nitro 3/h3 v2, typed routing and `$fetch`, Unhead 3, checks after every update
paths: **/*.vue, **/nuxt.config.*, **/package.json, app/**, server/**, pages/**, components/**, composables/**, layouts/**, middleware/**, plugins/**
requires: nuxt

Rules for projects on Nuxt 5, written against its nightly channel before the stable release. They add to
`CR-nuxt-*` and replace none of it; what holds for every Nuxt version (`buildDir`, local typecheck, icons,
`workspaceDir`, `createError`, test servers) is there. `init` checks this set when `package.json` names `nuxt` at
major 5 (`^5.0.0`, `npm:nuxt-nightly@5x`). Group IDs (`CR-nuxt5-<name>`) are stable and never reassigned; a group
whose purpose no longer holds gets a new ID and is listed as `retired:` in this header.

Reported cases, checks tied to a named nightly and workarounds with an upstream exit condition are in
`.act/coding/reference/nuxt5.md`, not loaded at start; read the section a rule points to when its symptom shows.

## `CR-nuxt5-channel` — Nightly channel and versions

summary: `nuxt-nightly@5x` as a tag, the lockfile as the only pin, pnpm re-resolving the tag, the nightly's `vue` range and peers, `engines.node` from the nightly, majors in step with Nuxt, `nuxt prepare` run by hand, DevTools explicit

- Until the stable release, list `nuxt` as `"npm:nuxt-nightly@5x"` — a tag, never a build number. If `npm install`
  (`pnpm install`) writes a fixed version, set it back to `@5x` by hand and install again (with pnpm that install is
  itself a Nuxt update, see below); only the lockfile pins the state. Drops once `nuxt/nuxt` tags `v5.0.0`
  (github.com/nuxt/nuxt/releases); then `^5.0.0`.
- Move forward with `npm update nuxt` (`pnpm update nuxt`), as a commit of its own, followed by the full check
  from `CR-nuxt5-checks`.
- Direct dependencies that Nuxt brings along stay on the same major as Nuxt does (e.g. `vue-router` 5,
  `@unhead/vue` 3); after every update, `npm ls <package>` (`pnpm why <package>`) shows one copy of each.
- The project's `engines.node` follows the nightly's `engines.node` (`npm view <nightly>@<version> engines`); compare
  them after every move and raise the project's (and `.nvmrc`, where there is one) in the same commit.
- Install `@nuxt/devtools` explicitly as a devDependency; run it only in the dev server and only with
  `NUXT_DEVTOOLS=1`, and confirm each browser once with the code from the dev terminal. Never set
  `devtools.disableAuthorization`.
- With pnpm and `nuxt` as an alias on the channel tag, every lockfile write (`pnpm add`, `pnpm install` after a hand
  edit, `pnpm update <package> --depth Infinity`) can re-resolve the tag and move Nuxt to a newer nightly; even with
  Nuxt pinned exactly in `package.json`, its subtree was re-resolved. So with pnpm, add, remove or update packages only right after a deliberate
  Nuxt update (own commit, full check chain), then confirm with `pnpm why nuxt` that Nuxt is unchanged. One package
  without Nuxt (a security fix): `.act/coding/reference/nuxt5.md` § Moving one package with pnpm without moving Nuxt.
  Drops once Nuxt 5 ships a stable release and the project leaves the channel tag.
- A nightly can raise its `vue` range and peer ranges such as `vue-router`, also within a major; a project entry
  left on the old minimum keeps a second copy. After every move, read the nightly's ranges (`npm view
  <nightly>@<version> dependencies.vue peerDependencies`, `pnpm view` alike), raise your entries to them, then `npm ls vue` /
  `pnpm why vue` (and for `vue-router`) shows one version. Packages Nuxt used to ship as its own
  dependencies (`vue`, `nitro`, `vue-router`) can turn into peers of a newer nightly; after each move, list its
  `peerDependencies` and make every one the project relies on a direct entry in `package.json`.
- Run `nuxt prepare` yourself after every update or install: the root `postinstall` does not always run, and lint
  then runs silently against an old generated ESLint config (see `.act/coding/reference/nuxt5.md` § `nuxt prepare`
  after an update or install).
- pnpm 11's `minimumReleaseAge` makes `pnpm update nuxt` take the newest nightly older than that age, counted from
  the moment it appeared on npm (possibly after its GitHub release): do not work around it; name the version
  actually installed in the commit and the upgrade log.
- After `dev` or `build`, read the diff of `package.json`: every entry the tooling added on its own is one you can
  explain.

## `CR-nuxt5-modules` — Modules under Nuxt 5

summary: `NUXT_B8013` means switched off, Pinia 4 with its peer, the i18n way back, `@nuxt/fonts` build errors, bundled icons, the Nitro v2 bridge only in modules

- `NUXT_B8013` switches off a module whose `compatibility` field does not match, with nothing but a warning: check
  the field before the update, read the warnings after it.
- Pinia 4: `@pinia/nuxt` 1 or later, `@vue/devtools-api` ^8 as a direct dependency.
- `@nuxtjs/i18n` from 10.6 on, also the release with Nuxt 5 support: keep `nitroContextDetection: false`, else a path
  without locale prefix answers 404 instead of a redirect (`.act/coding/reference/nuxt5.md` § `@nuxtjs/i18n` and
  `nitroContextDetection`).
- `@nuxt/fonts` 1.x: an unresolvable font breaks the production build (`.act/coding/reference/nuxt5.md` §
  `@nuxt/fonts` breaks the production build).
- Use the bundled icon setup from `CR-nuxt-ssr` and an E2E check that icons render and no request goes to the public
  Iconify API. Remove a leftover server-side icon provider or hand-set `allowQuery` (`.act/coding/reference/nuxt5.md`
  § Icon workaround of older `@nuxt/icon`).
- Never rebuild the Nitro v2 bridge (`NUXT_B9003`) in your own code.

## `CR-nuxt5-server` — Nitro 3 and h3 v2

summary: explicit imports from `nuxt/server`, `event.req` as a web request, typed bodies, `status`/`statusText`, no comma in export-line comments, security headers, CSP, early rejection, deleting files under the owner's dev server, a synchronous start check

- In `server/`, import `defineEventHandler`, `readBody`, `getQuery`, `createError` … from `nuxt/server`, and define
  plugins with `definePlugin` from `nitro`; `server/utils/` stays auto-imported.
- `useStorage` is deprecated: use `useKV` from `nitro/kv`; read server assets through the storage `assets:server`, a
  file path relative to the source works only in dev (`reference/nuxt5.md` § Server assets and `useKV`).
- `event.req` is the web `Request` (there is no `event.node`); read a multipart body with `event.req.formData()`.
- `readBody<T>()` with an `interface` of its own, fallback `.catch((): Body => ({}))`. The type is no validation —
  validate the body as before (e.g. with a schema library).
- Type a response at the return value (`const response: ApiThing = …; return response`), the type in `/types`
  (`CR-nuxt-root-folders`).
- Errors with `createError({ status, statusText })`; `statusText` in ASCII only (e.g. `'Unprocessable Entity'`),
  localized text goes into `data`. On the client, `createError({ data })` arrives under `response._data.data`; the
  field errors of a 422 sit under `…data.errors` (e.g. for Nuxt UI's `UForm.setErrors`).
- `useRuntimeConfig()` without `event`.
- In a folder Nuxt auto-imports (`app/composables/`, `app/utils/`, `app/types/`, `app/stores/`, `shared/utils/`,
  `shared/types/`, `imports.dirs`, `server/utils/`, `server/types/`) no comma in a line comment after an exported
  declaration: the export scan reads the word after it as one more export, and the server build can fail with
  `MISSING_EXPORT`. Put the comment above the line (`.act/coding/reference/nuxt5.md` § Comma in an export-line
  comment).
- Fixed security headers (not the CSP) go into a route rule `/**` in `nuxt.config`: Nitro 3 serves files from
  `public/` and `/_nuxt/` before the app's middlewares, so a header a middleware sets never reaches them. Check
  the headers against the production build.
- CSP: Nuxt 5 sets none itself; recipe, nonce in dev, dev reload script: `.act/coding/reference/nuxt5.md` § CSP.
- Early rejection (413, 401) with an unread body: no `Connection: close` stopgap needed; in dev a client with its
  own `Connection: close` still gets `ECONNRESET`. See `.act/coding/reference/nuxt5.md` § Keep-alive after an early
  rejection and § Early rejection in dev. A 404 "Cannot GET" or `ECONNRESET` in E2E runs against dev is no app
  error: `reference/nuxt5.md` § Dev-proxy race: 404 "Cannot GET" or `ECONNRESET` in E2E runs.
- After renaming or removing an export in `server/utils/`, restart your own test server before tests against it
  count; the owner's server only after asking (`R-safe-dev-server`). No transitional alias for the old name. Never
  set `NUXT_IGNORE_LOCK` or `NUXT_LOCK=0`.
- Deleting a file from an auto-imported folder under the owner's dev server: remove every use first, then delete the
  file; never empty a file as a stopgap (`.act/coding/reference/nuxt5.md` § Deleting files under the owner's dev
  server).
- A start check in a Nitro server plugin must not end with an asynchronous `throw` (the process keeps running, every
  request answers 500): run it synchronously, or log and `process.exit(1)` (`reference/nuxt5.md` § Asynchronous `throw` in a start check).
- A handler that returns a file stream answers `HEAD` itself: same headers, body `null`, and no file opened (or its handle
  closed). h3 v2 runs the GET handler for `HEAD` and drops the stream unread (`reference/nuxt5.md` § `HEAD` on a file
  stream).
- Memory growing with many distinct URLs (Nitro `3.0.261103-rc`): `reference/nuxt5.md` § Memory with many distinct URLs.
- Every runtime dependency goes into `package.json`, even one that is already there transitively.

## `CR-nuxt5-app` — Pages, routing, data fetching, head

summary: `import.meta.*`, `query` instead of `params`, typed `$fetch` and route targets, server `navigateTo` and the query, Unhead 3 with its og hint, no `baseUrl`

- `import.meta.*` instead of `process.*` (`import.meta.client`, `import.meta.dev` …).
- `query` instead of `params` in the options of `$fetch`/`useFetch`.
- `$fetch` is typed from the generated server routes: a wrapper that takes free paths gets a narrow signature of its
  own (`type FreeFetch = <R>(request: string, options: FetchOptions) => Promise<R>`) and converts `$fetch` with
  `as unknown as FreeFetch`, with a comment saying why.
- With typed pages and `@nuxtjs/i18n`, a page target is a route name without the locale suffix:
  `localePath({ name, params, query })` or `<NuxtLinkLocale :to="{ name: … }">` — for `navigateTo`, `router.push`,
  `NuxtLink` and a Nuxt UI `to` as well; a plain path gets no locale prefix and ends in a 404. Likewise build
  `definePageMeta({ redirect })` relative to the current path.
- A string target (a helper returning a string, `localePath({ name: <string> })`) fails the type check of a newer
  `@nuxtjs/i18n`: return a typed named route target, `NuxtLinkLocale` sets the locale (`reference/nuxt5.md` § Typed
  locale targets).
- Unhead 3: no `hid`/`vmid`, deduplicate with `key`; a dev hint about `og:*` or the description is a finding,
  except `og-missing-title` on a page that has other `og:` tags but no `og:title` (leave the other `og:` tags out
  there too; `.act/coding/reference/nuxt5.md` § Unhead `og-missing-title`). One validate rule cannot be silenced from
  `nuxt.config`, and the rule `inline-style-size` fires in dev: `reference/nuxt5.md` § Silencing one Unhead validate rule.
- `experimental.staticRoutes` makes `addRoute` throw and switches on `early404`; compare what an unknown path
  answers in the production build before and after (`.act/coding/reference/nuxt5.md` § `experimental.staticRoutes`
  and runtime route changes).
- Every page sets its title, a public page its description too; the fallbacks (title template, `og:site_name`,
  default description) go into `app.vue` **and** `error.vue`, since Nuxt renders `error.vue` in place of `app.vue`.
  A head value that is missing is left out, never passed as `undefined` — `useSeoMeta({ description: undefined })`
  removes the fallback (so the `og:title` case above is solved by leaving tags out, not by `undefined`).
- A server-side `navigateTo` in middleware re-encodes the query, which silently breaks signed parameters and OAuth
  return links: pass a relative same-origin target with `external: true` and test the exact `Location` search string
  (`.act/coding/reference/nuxt5.md` § Server-side `navigateTo` and the query).
- No `compilerOptions.baseUrl` in `tsconfig.json` — Nuxt ignores it; aliases go into `nuxt.config.ts` only
  (`CR-nuxt-basics`).

## `CR-nuxt5-checks` — Checks after every Nuxt update

summary: the full check chain, the type error list compared rather than counted, warnings compared per nightly, copies and `invalid` in the tree, workarounds against upstream, a build or guard test before commits to auto-imported folders or `nuxt.config`, a record

- Save the typecheck output before the update and compare the errors afterwards — the list, not the count.
- Then `npm run lint`, `typecheck` (locally the way `CR-nuxt-tests` names), `test`, `build`, `dev` (main pages
  answer 200, no hydration warning), the main pages once more against the built server with the browser console
  read (a module can break there only), and `test:e2e`; `dev` and the built server as your own test servers
  (`R-safe-dev-server`), stopped afterwards.
- Also between updates, a commit that changes `server/`, `shared/`, another folder the export scan reads (the list
  in `CR-nuxt5-server`) or `nuxt.config` runs `build` or a guard unit test besides lint, typecheck and tests: they
  stay green on a broken export scan, only the build fails (guard test: `.act/coding/reference/nuxt5.md` § Comma in
  an export-line comment). Build with its own `buildDir` and Nitro output dir as `CR-nuxt-tests` says, never into
  the owner's `.nuxt/` while their dev server runs (`R-safe-dev-server`).
- Keep the list of warnings per nightly and compare it after each update, as with the type errors; a new warning is
  looked up before it is accepted. Known entries: `.act/coding/reference/nuxt5.md` § Known warnings.
- Read the warnings (`NUXT_B8013`, `NUXT_B9003`, `[unhead]`), check for duplicate copies, run
  `python .act/scripts/security_scan.py --deps` (an `@nuxt/schema` 4.x copy hit by the `workspaceDir` advisory is
  expected: `reference/nuxt5.md` § Expected `@nuxt/schema` hit in the dependency scan).
- Count copies with `npm ls <package>` / `pnpm why <package>`; folders under `node_modules/.pnpm` left from earlier
  installs stay until pnpm prunes them (`modulesCacheMaxAge`) and are not copies.
- `npm ls --all 2>&1 | grep invalid`: fix a stale resolution with `npm update <package>` (pnpm: `pnpm why`, `pnpm
  update <package>`, under the pnpm line of `CR-nuxt5-channel`); report only entries not yet in the upgrade log.
- Check every workaround in this set and in the lookup file against the upstream issue or release it names; drop the
  one whose condition is met, and note it in the upgrade log. A workaround's exit condition describes the upstream
  issue in words, so that a fix is noticed.
- Record every break in an upgrade log of the project (e.g. `docs/project/nuxt-5-upgrade.md`): the symptom quoted in
  short, the cause checked or marked **assumption**, the fix, the location. A general lesson becomes an own rule in
  `docs/project/coding_rules.md` and goes to the template through `act-feedback`.
