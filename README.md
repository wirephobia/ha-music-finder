# Music Finder

A small Home Assistant integration that sits on top of the built-in **Music Assistant** integration and gives dashboards what its own actions leave out:

- **Per-account playlists**: list the playlists of one Spotify (or other) account, not the merged library.
- **Search**: search and get results ready to play with a chosen account.
- **Play**: play a result on a speaker (a Sonos or any other player Music Assistant also manages), using that account.
- **Queue**: the playing item, the name of what was started, and the upcoming items.

All four are actions that return a response, so custom dashboard cards can call them for any logged-in user.

Requires the Music Assistant integration to be set up. Accounts are Music Assistant music providers: each must be shared (not owned by one Music Assistant user) to be visible to Home Assistant.
