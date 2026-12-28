# The public page

The 25 December landing page, unchanged in design. The only additions: the header button downloads the newest
release from GitHub, and one answer under Questions says how to get it.

It is plain files, with no build step. To put it online, host this folder (without this file) as a static site, with
the film beside `index.html` as `neyvia.mp4`: a 720p copy under 25 MB, which stays out of this repository. ChatGPT
Sites takes it as is. Then make `og:image` in `index.html` the full address of `assets/share.jpg`, so shared links
show a picture.
