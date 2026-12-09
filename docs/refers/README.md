# UniXNU documentation mirror (Chinese)

Snapshot of <https://unixnu.com/zh/> taken 2026-12-09T16:46:49Z.

| | |
| --- | --- |
| Pages | 690 (690 ok, 0 failed) |
| Source HTML | 144.4 MB |
| Markdown | 15.7 MB |
| Images | 1 files, 0.0 MB |

Sections: `building` 1, `concepts` 5, `contributing` 2, `devices` 587, `drivers` 45, `guide` 8, `index` 1, `porting` 28, `reference` 9, `xnu` 4

Every page is converted from the rendered site: `<main>` only, VitePress
navigation removed, site links rewritten to the mirrored files, and body
images stored under `assets/`. Each file carries a front matter block with
its source URL, title, fetch date and source-HTML hash; `manifest.json`
records the same per page and is the coverage authority.

## Regenerate

```sh
python scripts/mirror-unixnu-docs.py            # full refresh
python scripts/mirror-unixnu-docs.py --update   # only pages whose HTML changed
python scripts/mirror-unixnu-docs.py --check    # report drift, write nothing
```

Options: `--jobs N`, `--limit N`, `--no-assets`, `--offline`, `--pandoc PATH`.

## Notes

- The page list comes from the `__VP_HASH_MAP__` embedded in the locale
  index; the site has no sitemap. Device pages are generated from device
  records and are mirrored as rendered.
- In-page anchor links keep the site slugs, which differ from GitHub's
  heading slugs in Chinese text.
- Content and its license belong to UniXNU: BSD-2-Clause-Patent,
  <https://unixnu.com/zh/>.
