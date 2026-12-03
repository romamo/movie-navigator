# Movie navigator

A board of films to watch, built from Kinopoisk data: rows are years (or decades), columns are genres, and each cell holds the best film that passes the filters and that you have not watched yet. A cell opens its top ten; a title opens the film's card with its poster, description, director, cast and links to the trailer and the reviews. «Не хочу смотреть» hides a film for good and keeps the list on the server, so it follows you across devices

The page is in Russian, like its data

## Parts

- `navigator.py`: `fetch` reads the film pool from the [poiskkino.dev](https://poiskkino.dev) API (formerly kinopoisk.dev) into `<data>/films.jsonl`; `build` joins it with your watched list `<data>/watched.txt` and writes the page's data: `data.json` for the board and `details/NN.json` for the film cards, which the page loads only when a card opens. Python 3.15, standard library only
- `site/index.html`: the page, one file, no build step
- `worker/index.js`: a Cloudflare Worker that serves the page and keeps the «Не хочу смотреть» list in Workers KV. Its API answers only requests that passed [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/), checked by the Access token's signature and audience
- `wrangler.example.jsonc`: the Cloudflare configuration to copy and fill in

Your data (the pool and your watched list) and your Cloudflare configuration stay out of this repo: keep them in a folder or a private repo of your own and pass it as `--data`

## The pool

The free poiskkino.dev plan serves 200 requests a day, 250 films a request and at most 10 pages a query, so `fetch` reads the pool in 20-year spans before 2000 and decades after, and halves a span that still needs more pages. A full read takes about 40 requests. Defaults: films and cartoons, KP rating 6.5 or more, 10 000 KP votes or more, 1920–2026 (`--min-rating`, `--min-votes`, `--year-from`, `--year-to`)

`build` drops films of the genres in `EXCLUDED_GENRES` (concert, anime) and films whose only production country is in `EXCLUDED_SOLE_COUNTRIES`, so a new `fetch` never brings them back

The token comes from the @poiskkinodev_bot Telegram bot; put it in `POISKKINO_TOKEN` or, on macOS, in the keychain:

```bash
security add-generic-password -a "$USER" -s poiskkino.dev -w
```

The API has no trailers for these films, so the card links to a YouTube search; review texts would cost one request per film, so the card links to the film's reviews on Kinopoisk

## Your watched list

Kinopoisk answers a plain HTTP request with the Yandex sign-in page, so the list is read in a browser. Open `https://www.kinopoisk.ru/user/<your user id>/votes/` (your profile must be public), set `USER` and run in the console:

```js
const USER=0;const m=new Map();for(const vs of ['novote','vote'])for(let p=1;;p++){const h=await (await fetch(`/user/${USER}/votes/list/vs/${vs}/perpage/200/page/${p}/`)).text();const d=new DOMParser().parseFromString(h,'text/html');const it=[...d.querySelectorAll('div.item')];if(!it.length)break;for(const x of it){const a=x.querySelector('.nameRus a');if(!a)continue;const id=+a.getAttribute('href').match(/\/(?:film|series)\/(\d+)/)[1];const v=x.querySelector('.vote')?.textContent.trim();m.set(id,v&&+v?`${id}:${+v}`:(m.get(id)||`${id}`));}if(p>20)break;}
[...m.values()].join(',')
```

Save the printed line to `<data>/watched.txt`: `id` or `id:vote`, comma-separated

## Build and run

```bash
uv run navigator.py --data ../my-data fetch
uv run navigator.py --data ../my-data build --out dist
cp site/index.html dist/
```

Copy `wrangler.example.jsonc` next to your data as `wrangler.jsonc`, create the KV namespace (`wrangler kv namespace create movie-navigator-skip`) and put its id in. `wrangler dev` serves it locally; put `DEV_SKIP_AUTH=1` in `.dev.vars` there so the API works without Access. `wrangler deploy` publishes it; then put an Access application in front of the Worker's hostname and set `ACCESS_TEAM_DOMAIN` (`<team>.cloudflareaccess.com`) and `ACCESS_AUD` (the application's audience tag)

Tests: `uv run --no-project --python 3.15 python -m unittest test_navigator`
