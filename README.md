# Flight Tracker

LED-matrix style display of planes around you, with a draggable 3D globe that shows the selected flight's route.
Standard-library Python only, no installs. Planes from [adsb.lol](https://adsb.lol), routes from [adsbdb.com](https://www.adsbdb.com).

## Run

    python flight_tracker.py --lat 51.45 --lon -0.97 --radius 40

Open http://localhost:8080. On an iPad on the same Wi-Fi, open the address the script prints
(add `#display` for full-screen display mode).

## Deploy

A `Dockerfile` is included. Works on Render, Railway, Fly.io, etc. Optional environment variables:
`LAT`, `LON`, `RADIUS` (default view), `PORT` (set by most hosts), `TRUST_PROXY=1` (set in the Dockerfile).

## Notes

- Flight lookups are cached for 5 s and each visitor is limited to 90 requests/minute, to be kind to the free upstream APIs.
- Logos come from [sexym0nk3y/airline-logos](https://github.com/sexym0nk3y/airline-logos), flags from
  [lipis/flag-icons](https://github.com/lipis/flag-icons), country outlines from
  [johan/world.geo.json](https://github.com/johan/world.geo.json).
