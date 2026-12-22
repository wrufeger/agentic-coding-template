# Nuxt 5 lookup

Not loaded at start: read the section a rule in `.act/coding/nuxt5.md` points to when its symptom shows. Each section holds the full text of a case reported by a project, a check tied to a named nightly, or a workaround with its exit condition.

## `nuxt prepare` after an update or install

Checked on nightly `5.0.0-2611281251`: the root `postinstall` runs after an update that changed something, but not after an up-to-date install, an update without change or a frozen install. Reported: once it did not run even after a real `pnpm update`, and lint then ran silently against the old generated ESLint config.

## Moving one package with pnpm without moving Nuxt

To move a single package (a security fix) without moving Nuxt, with pnpm: set `nuxt` in `package.json` for the run to the exact version the lockfile holds, update the package, restore `package.json`, then set the lockfile's specifier for `nuxt` back to the channel tag. Afterwards `pnpm install --frozen-lockfile` must pass and the lockfile diff shows new entries only, none changed or removed; otherwise start over as a deliberate Nuxt update. A nightly CLI that moved along is taken back in the lockfile. The same steps lift the module copies named in `CR-nuxt5-checks` to the fixed version without moving the nightly. Drops with the pnpm line in `CR-nuxt5-channel` (once Nuxt 5 ships a stable release and the project leaves the channel tag).

## `@nuxtjs/i18n` and `nitroContextDetection`

From `@nuxtjs/i18n` 10.6 on: `i18n.experimental.nitroContextDetection: false`. Without it the server answers a path below the root without locale prefix with 404 instead of a redirect, and only the client redirects (checked with `@nuxtjs/i18n` 10.6.0 on nightly `5.0.0-2611281251`). The release with Nuxt 5 support is out and nuxt-modules/i18n#4066 is closed, but the line is still needed: without it a dynamic route without locale prefix and with a query answers 404 instead of a redirect. Drop the option once the server redirects such a route; check that on the server, not only the root and a static page (only the full E2E run showed the difference). The newer version needs a newer major of `@intlify/h3`; a direct dependency entry must follow it. `experimental.nitroViteEnvironment: false` is no longer needed from nightly `5.0.0-2611031025` on; remove it once `build` and the E2E tests pass without it.

## `@nuxt/fonts` breaks the production build

`@nuxt/fonts` 1.x (`@nuxt/ui` pulls it in as well): a font that cannot be resolved breaks the production build (`throwOnError` applies outside dev); in dev it is only a warning. `fonts.throwOnError: false` makes it a warning again. Taken from the module's code and release notes, not reproduced with a real font error.

## Icon workaround of older `@nuxt/icon`

Older `@nuxt/icon` versions needed a workaround: a server-side icon provider plus a hand-set cache `allowQuery` for the icon endpoint. It is no longer needed from `@nuxt/icon` 2.6.3 on (reported on Nitro 3); look for both in the config and remove them.

## Comma in an export-line comment

In a folder auto-imported by Nuxt no comma in a line comment after an exported declaration: the export scan (`scanDirExports` from `unimport`, which reads exports with `findExports` from `mlly`) reads the word after the comma as one more export (checked on nightly `5.0.0-2611281251` with `@pinia/nuxt` 1.0.3). The scan reads, app side, `app/composables/`, `app/utils/`, `app/types/`, `shared/utils/`, `shared/types/` and `imports.dirs`; server side `server/utils/`, `server/types/`, `shared/utils/`, `shared/types/`; `@pinia/nuxt` adds `app/stores/`. The wrong name lands in the generated import lists from every one of them (from `app/types/` and `app/stores/` only in declaration files); after `export type` or `export interface` nowhere. The server build fails with `MISSING_EXPORT` only from the four folders that feed `.nuxt/types/server-imports.mjs`, and only when a module keeps that file from being tree-shaken (seen with `@nuxtjs/i18n` 10.6.0). Put the comment above the line, in every scanned folder. Drops once the generated files list only real exports (no upstream report known).

Guard test for a commit that touches these folders: it runs Nuxt's export scan over each scanned folder (`scanDirExports` from `unimport`), compares its names with the real exports read through the TypeScript compiler API, and has a fixture with the comma case that must be caught.

## CSP

Reported by a project, not reproduced: Nuxt 5 sets no CSP itself and no CSP module supports it yet. Set the CSP header in a server plugin on `render:html` (`useServerHooks` from `nuxt/server`), with hashes for the fixed inline scripts and a nonce per request on the payload script; Nuxt puts a nonce on its own streaming scripts only if a head script already carries one. A CSP an early middleware sets overrides the renderer's, so set one there only for API routes. Drops once a CSP module (e.g. `nuxt-security`) declares Nuxt 5 support.

Strict nonce CSP in dev: the dev error badge takes the nonce set in `render:html` (checked by a project on nightly `5.0.0-2611281251` in a browser under a strict nonce CSP, with the upstream fix of Nuxt 4.7.0); remove a dev-only workaround that hands the badge the payload script's nonce, and note it in the upgrade log. Nitro's reload script on 5xx pages in dev (reported on Nitro 3.0.261103-rc, not re-checked) has no nonce at all; expect one CSP message from it and filter it out of console checks. An E2E helper provokes the error with a 5xx response. Drops once the dev reload script on 5xx pages gets a nonce of its own.

## Keep-alive after an early rejection

Keep-alive after an early rejection (413, 401) with an unread body needs no stopgap: the hang is fixed upstream (the body stream is created only when read, in the shared body-buffering wrapper; in Nuxt 4.7.0). Checked on nightly `5.0.0-2611281251` without any workaround: no hang with a handler or a middleware, one keep-alive socket reused, eight parallel raw clients. Remove a `Connection: close` stopgap from that nightly on and note it in the upgrade log; keeping it is not the safe side, since closing the socket while a client is still uploading a large body costs parallel clients their response (`ECONNRESET`).

Test the keep-alive case with a POST over the limit followed by a second request through the same agent: it checks that the upstream fix holds. The dev case needs several raw `node:http` clients with `agent: false` in parallel against `nuxt dev`, sending a body just above the limit; a probe with keep-alive clients only does not find it.

## Early rejection in dev

Early rejection in dev: read the request body to its end before the early rejection. Only for unsafe methods, only with a known length up to the largest upload limit, never a body that is already read or locked, and around the whole middleware chain (`next()` in a try/catch), not only your own guard. Unit tests pass their own stub for `next`.

Checked on nightly `5.0.0-2611281251`: clients that send their own `Connection: close` (Node `agent: false`) with a body just above the limit, several in parallel against `nuxt dev`, never get the early 413; the dev proxy aborts with `ECONNRESET`. Browsers and keep-alive clients are not affected. Reported by another project: under `nuxt dev` a `Connection: close` the app sets does not reach the client (the CLI proxy answers keep-alive). Drops once `nuxt dev` delivers the early answer to such a client without the draining.

## Dev-proxy race: 404 "Cannot GET" or `ECONNRESET` in E2E runs

E2E runs against the dev server now and then fail with a 404 "Cannot GET <api route>" or `ECONNRESET` (one project, nightly with Nitro 3 rc and Node 26; unlike the early-rejection hang above): the dev proxy reuses a keep-alive socket exactly when the worker's idle limit closes it, and Vite's middleware mode turns the failed request into a 404. Check the server log first; it is no error of the app. It ends with a time limit on the proxy's agent below the worker's idle limit, or a retry in the proxy; neither is settable in `nuxt.config`, and a package patch changes the lockfile (with a nightly, do it only together with a Nuxt update you want anyway). A longer keep-alive time on the server makes the race rarer, not gone. Store the dev server's output of a red run with the CI results.

Stopgap recipe: a package patch on the proxy's agent that sets an idle limit below the worker's. Reported by one project: no failures in a probe against the real dev server, CI green. The patch entry lands in the package manager's workspace file, and on a nightly that file is touched only together with a deliberate Nuxt update. Drops once the proxy sets a limit itself or retries on a closed socket.

Side note: start a probe's test server through the package manager's script, not through Nuxt's CLI file directly; otherwise the module path is missing and the Tailwind 4 import fails.

## `nuxt dev` lock and port takeover

Reported for the Nuxt 5 CLI: `nuxt dev` locks its `buildDir` and refuses a second dev server on it, and on the same port a non-interactive `nuxt dev` ends a non-interactive holder, so a test runner on the owner's port can stop the owner's server (`R-safe-dev-server`). A stale lock file in a test server's own `buildDir` may be removed before start only when its process is gone or its PID now belongs to another process, never by its age.

## Deleting files under the owner's dev server

Deleting a file from an auto-imported folder (`server/utils/`, `app/composables/`, `app/components/`) while the owner's dev server runs: remove every use first, then delete the file; the server keeps answering (checked on nightly `5.0.0-2612071955` with `nuxt dev`, a file no longer used anywhere, also right after its last use was removed, before and after a restart). A file still in use breaks only its users: a server route that still calls a deleted util answers 500, also after a restart; a component still used as a tag leaves the Vue warning "Failed to resolve component"; a component still imported explicitly answers 500 on that page. Never empty a file as a stopgap: an empty (0-byte) component already breaks every page that uses it with a 500, and the next restart registers the empty file again. Reported on an earlier nightly: a delete that left every page at 500; if that happens, only a restart helps, and the owner's server is restarted only after asking (`R-safe-dev-server`).

## Asynchronous `throw` in a start check

A start check (required config, environment) in a Nitro server plugin must not end with an asynchronous `throw`: under Nitro 3 the process keeps running, later plugins never run and every request answers 500 (checked by a project on nightly `5.0.0-2611281251`, production build); a synchronous `throw` ends the start with exit code 1. Run the check synchronously, or log the error and end the process with an exit code (`process.exit(1)`); unit tests stub the process exit.

## Memory with many distinct URLs

Memory (reported for Nitro `3.0.261103-rc`): the lookup of public files keeps an entry for every new URL, so memory grows with many distinct URLs (crawler traffic); fixed on Nitro's main branch, unreleased (the newest release is still `3.0.261103-rc`). Watch the memory of a long-running built server over many distinct URLs. A workaround (reported: a small build plugin) drops with the first Nitro release after `3.0.261103-rc` that carries the fix.

## `HEAD` on a file stream

For `HEAD`, h3 v2 calls the same handler as for `GET`, throws its body away and never closes it. With a file above about
64 KB (reported) the handle leaks until the garbage collector runs, and Node 26 raises `ERR_INVALID_STATE` for it; a `GET`
the client breaks off is fine. Reported with h3 2.0.x, unchanged in `src/response.ts` on h3's `main` on 2026-12-22. Drop
the line in `CR-nuxt5-server` as soon as h3 closes such a body itself.

## Unhead `og-missing-title`

Unhead 3 reports `og-missing-title` on a page that carries other `og:` meta tags (often set app-wide) but no `og:title` (checked in Unhead 3.4.3, the validate plugin in `dist/plugins.mjs`). On a page that deliberately has no `og:title` (private page, error page), leave out the other `og:` tags there too; where that is not possible, treat the hint as a known false positive and re-check it after each Unhead update.

## Silencing one Unhead validate rule

Nuxt wires Unhead's validate plugin through its Vite plugin with only `{ root }` (checked by source reading on nightly `5.0.0-2612071955`, Unhead 3.5.5), so a per-rule setting such as `rules: { 'og-missing-title': 'off' }` has no way in from `nuxt.config`; only the whole validator switches off (`unhead.vite.validate: false`), which hides real cases. The hint about deprecated `twitter:` meta tags also shows in the server log. Reported by a project: the rule `inline-style-size` (default limit 14 KB) fires on almost every page in dev because embedded styles are not minified there. To silence one rule in dev, switch the whole validator off and add a dev-only plugin that registers the validate plugin with only that rule off on Nuxt's head instance; take the head helper from the auto-import, not from the `unhead` package, whose direct import raises a warning of its own. Switch off only a rule no page can satisfy (such as `inline-style-size` in dev), never `og-missing-title`. Drops once `nuxt.config` can pass rules to the validate plugin.

## `experimental.staticRoutes` and runtime route changes

Read from the schema of nightly `5.0.0-2612071955`, not run against a build; the CPU figure is reported: for an app with many pages and no routes added at runtime it builds the route matcher once per process instead of per request (reported: 9 to 14 % less CPU per request). It makes `router.addRoute`, `removeRoute` and `clearRoutes` throw and switches on `experimental.early404` unless that is set to false: a path that can match no page gets a 404 without the Vue app, its plugins or middleware loading on the server (for `ssr: false` routes a 404 instead of the SPA shell). Not in dev, with hash mode, a root-level catch-all page or router options that change the routes. Compare what an unknown path answers in the production build (status, page, headers) before and after switching it on.

## Server-side `navigateTo` and the query

A server-side `navigateTo` in middleware rebuilds `Location` from the router path, so the query comes out in the router's encoding (reported from nightly 2611151847): signed parameters, OAuth return links and shared links break without any error. On the server pass a relative target of the same origin with the option `external: true` (with `@nuxtjs/i18n` build that target with `localePath(...)`, else it loses the locale prefix); on the client leave navigation to the router. A test compares the exact search string in the `Location` header.

## Typed locale targets

A newer `@nuxtjs/i18n` types the targets of `localePath` and `NuxtLinkLocale` strictly against the generated route list; a helper that returns a string for `:to` and `localePath({ name: <string> })` break the type check. Recipe: keep the route names as strings in a folder that is also checked in the server context; cast at the boundary to the app, with a comment saying why; a unit test checks every name against the page files.

## Server assets and `useKV`

Nitro 3 deprecates `useStorage` in favour of `useKV` from `nitro/kv`. Server assets are readable through the storage `assets:server` and are included in the build; reading through the file system with a path relative to the source works only in the dev server.

## Known warnings

Known entries of the warning list `CR-nuxt5-checks` asks for:

- `The rollup:before hook is deprecated` in the production build comes from `@nuxt/fonts` before 1.2.1 (checked: 1.2.0 shows it, 1.2.2 does not, on nightly `5.0.0-2612071955`). `@nuxt/ui` 4.13.1 still pulls 1.2.0: lift that copy as the single-package section above describes. Drops once `pnpm why @nuxt/fonts` (`npm ls`) shows no copy below 1.2.1.
- `NUXT_E5002` in the dev log of E2E runs (reported): a page left while the app manifest is still being fetched, only with payload extraction on; no app error.
- An occasional 404 "Cannot GET" or `ECONNRESET` while E2E runs against the dev server: the dev-proxy race above, not an app error. Store the dev server's output of a red run with the CI results.
- A `MaxListenersExceededWarning` about `close` listeners on the server response in the nightly's `nuxt dev` is toolchain noise: the listeners come from the CLI, Vite, the server layer and stream helpers (with a TTY also the CLI's interface), their number depends on the kind of request, not on uptime, and falls back to none once the response closes; application code does not reach the response. Plain CLI output without the interface avoids it. It also appears on sockets after a reload in the dev server, without a leak; restarting your own dev server clears it (reported). Investigate only if it also shows in the production build or grows with a stream's lifetime. Drops once the warning no longer appears in `nuxt dev` on a current nightly.
- A build warning `INEFFECTIVE_DYNAMIC_IMPORT` (a module is imported both statically and dynamically, so the dynamic import makes no chunk of its own) is usually no finding: behavior is the same, only the split is missing. It is a finding when that dynamic import was meant to break an import cycle or to keep code out of the bundle on purpose.

## Expected `@nuxt/schema` hit in the dependency scan

Under the nightly, common modules still pull `@nuxt/kit` 4.x and with it an `@nuxt/schema` 4.x: the dependency scan reports the `workspaceDir` advisory (`CR-nuxt-basics`) on that copy, not on the nightly, so the hit is expected. Lift the copy as the single-package section above describes. Drops once the common modules depend on a Nuxt 5 kit.
