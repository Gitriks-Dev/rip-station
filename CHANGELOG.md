# Changelog

Patch notes for every Rip Station release, newest first. Each version gets its own GitHub release.

**Version numbers** are `MAJOR.MINOR.PATCH`:
- **MAJOR:** a big change to how Rip Station works or looks, or one that needs the Docker setup changed.
- **MINOR:** a new feature or setting.
- **PATCH:** a bug fix, a wording change or a small tweak.

The page shows the running version at the bottom of the settings panel (gear icon).

## [Unreleased]

## [24.26.4] - 2026-12-29

### Changed
- **The Upscaler button is hidden now that the Pokémon show is finished.** It only comes back while there's something to upscale, such as after you rip another Pokémon DVD, and goes away again when that's done. Your upscaled episodes stay as they are.
- Pokémon movies on Blu-ray no longer say that they won't be upscaled.

## [24.26.3] - 2026-12-29

### Changed
- **When the drive locks up on a damaged spot, Method 2 opens the tray by itself** and your phone tells you to push it back in. It used to ask you to unplug the drive, but with Blade Runner that didn't help and ejecting the disc did. You're only asked to unplug it if the tray doesn't open.
- A disc with an unfinished Method 2 copy goes straight on with Method 2. It used to start with Method 1 again, which would lock up the drive on the same spot.

## [24.26.2] - 2026-12-29

### Fixed
- **Method 2 carries on after you plug the drive back in.** With Blade Runner it kept asking to unplug the drive again, even right after that was done. The drive needs a while before it can read a 4K disc, and Rip Station tried only once, too early. It now keeps trying for about 4 minutes after a replug, and the page says it's waiting for the drive.
- While it waits for you, it also tries the drive by itself now and then, and carries on if the drive works again.
- Method 2 no longer asks for a replug when the drive isn't the problem, such as when the NAS is full. It says what's wrong instead.
- The log now says why the disc didn't open again.

## [24.26.1] - 2026-12-23

### Fixed
- **The Dolby Vision logo shows from the start of a rip.** Dune was shown as plain HDR10 while it ripped, although the disc has Dolby Vision. MakeMKV did say so, but in a short code Rip Station didn't recognize, so the logo only appeared once the movie was finished. The movie itself was never affected.

## [24.26.0] - 2026-12-22

### Added
- **Method 2 now gets movies off damaged discs.** It copies the way you saved Revenge of the Sith and A New Hope on the PC. Each piece of the movie is checked against the disc's own checksums. When the drive can't read a spot, Rip Station jumps past it and works back from the other side, so only the unreadable part is missing. It still starts by itself when Method 1 fails, for Blu-ray and 4K discs. DVDs are copied the way they were.
- **It carries on when the drive drops out.** Rip Station first waits for the drive and restarts its USB connection. If that isn't enough, your phone tells you to unplug the drive and plug it back in, and the copy goes on by itself after that. It waits up to 12 hours.
- **An unfinished copy is kept for 14 days.** Stop the rip or take the disc out, and the next try carries on from there. Spots that couldn't be read get another chance, in case you cleaned the disc.
- **You're told what's missing.** The page, the history and your phone say where the gap is, like "about 4 seconds are missing at 1:05:23". If more than 30 seconds are missing, Rip Station asks before it files the movie.

### Changed
- Method 2 no longer warns that it probably won't work on 4K discs. The checksums show right away if the disc's 4K lock is on, and Rip Station then has MakeMKV open the disc again.
- Method 2 copies only the video files the movie uses, not every file its playlist mentions.

### Fixed
- Unplugging the drive and plugging it back in no longer needs a restart when the NAS gives it a new name.

## [24.25.1] - 2026-12-21

### Fixed
- **The Tom and Jerry extras disc (disc 6) is ripped as extras.** Eight of its extras are as short as a cartoon, so it was taken for a disc of shorts: only those eight were ripped, the long extras were left out, and filing would have failed because all 114 shorts are already in. Now all 14 extras are ripped and filed in Specials.

## [24.25.0] - 2026-12-21

### Added
- **Method 3: the whole disc in one go.** A new button next to Method 1 and Method 2, made for discs full of short titles like the Tom and Jerry box set. Until now MakeMKV read the whole disc again before every short, about a minute each time, which added roughly 20 minutes to a 24-short disc. Method 3 has MakeMKV read the disc once and save every short in one run. Rip Station then checks each short, and any that didn't come out whole is ripped again on its own with Method 1, so one bad spot still costs only that short. The list on the page still shows each short as it's saved.
- Method 3 is off unless you pick it. Picked while the first short is still ripping, it switches straight away; picked later in a disc, it starts with the next disc. Once picked it stays on for the next discs (also after a restart) until you pick Method 1 or 2. It isn't used on discs where it would also have to rip a long Play All or extras, on single movies or on family discs; the page says so when that happens.
- It only saves the time spent re-reading the disc. The copying itself goes as fast as the drive reads.

## [24.24.2] - 2026-12-21

### Fixed
- **Tom and Jerry disc 1 no longer counts a silent clip as the first cartoon.** The disc starts with a 6-minute clip with no sound (a menu or picture reel). It was ripped as "Puss Gets the Boot", which pushed every name after it one place off. Titles with no sound are now left out of the Tom and Jerry discs, so the 22 shorts on disc 1 get their right names.

## [24.24.1] - 2026-12-21

### Fixed
- **The Pokémon collection names now actually get set.** Jellyfin turned down the change in 24.24.0 (it can't lock a sort name, and it trips over its own scrubbing-preview info on movies that have it), so nothing was renamed or moved. Both are fixed.

## [24.24.0] - 2026-12-21

### Added
- **The Pokémon movie collections in Jellyfin have matching names.** The movie database Jellyfin uses splits the Pokémon films into one collection per era, but the first one was just called "Pokémon Collection" next to names like "Pokémon: Diamond and Pearl Collection". Now they all read the same way (Pokémon: Original Series, Advanced Generation, Diamond & Pearl, Black & White, XY, Sun & Moon, Alternate Continuity and Journeys Collection), they're listed in era order, and the names are locked so Jellyfin keeps them. Each Pokémon movie sits in exactly one of them. Jirachi Wish Maker and Destiny Deoxys, which were moved into the first collection by hand yesterday, go back to Advanced Generation. Rip Station checks this a minute or so after anything is filed and once when it starts. Only the collections change; the movies themselves aren't touched.

## [24.23.1] - 2026-12-21
### Fixed
- When Method 2 can't copy part of a disc (the drive can't read that spot at all), the page now says Method 2 stopped at how many GB, and the rip ends with the usual "didn't rip with Method 1 or Method 2" message, instead of a bare "I/O error".

## [24.23.0] - 2026-12-21
### Added
- A **Method 1 / Method 2** switch under "Stop this rip". Pick Method 2 and the title that's ripping stops and goes straight on with Method 2; the pick holds for the rest of the disc. Pick Method 1 during Method 2 to go back. Hover over (or tab to) a method to see its steps. The method that's running has a dot.

### Fixed
- Method 2 never got past its first step on the NAS: it asked MakeMKV for the disc key in a way MakeMKV refuses ("Backup source must start with disc:"). It now asks the right way, and the log says what MakeMKV answered if the key still doesn't come.

### Changed
- Method 2 no longer skips discs that lock their video between the drive and the NAS (every 4K disc). It warns that it will probably not work and tries anyway, so it can be tested on 4K discs.

## [24.22.2] - 2026-12-21
### Changed
- Method 2 first checks whether a Blu-ray locks its video between the drive and the NAS (every 4K Ultra HD disc does, and a few regular ones). A plain copy of such a disc can never be unlocked, so Rip Station now says so right away instead of spending an hour copying the disc for nothing.

## [24.22.1] - 2026-12-21
### Changed
- Method 2 shows all its progress on the page: which of its three steps it's on (getting the disc key, copying the disc, making the movie from the copy), how many GB are done out of how many, the speed, the time left and the overall percent.

## [24.22.0] - 2026-12-21
### Changed
- Ripping now has two methods instead of "try 2" and "try 3". **Method 1** rips straight from the disc, once. If it fails, **Method 2** copies the disc's files the ordinary way and makes the title from that copy (the trick from 24.21.0), for DVDs as well as Blu-rays, wherever the disc fails. The page and the log say which method is running. Ripping the same title again more slowly rarely helped, so those extra tries are gone.

## [24.21.0] - 2026-12-21
### Added
- When the drive can't rip a movie on a Blu-ray (it keeps failing at the same spot, like the second movie on Pokémon Black and White disc 1), Rip Station now tries another way before giving up: it copies that movie's files off the disc the ordinary way, gets MakeMKV's small key file for the disc, and makes the movie from the copy on the NAS. The page shows "copying the disc" and then "making it from the copy". The copy is deleted afterwards. The trick was worked out by hand on this disc first.

## [24.20.0] - 2026-12-21
### Changed
- On a disc that holds several movies, each movie you've picked is filed for Jellyfin as soon as it's ripped, while the rest of the disc keeps ripping. You no longer wait for the whole disc. A movie you haven't picked yet waits until you pick it, like before.
- If a disc like that is ripped again (say the rip got stuck partway), movies that were already filed are skipped instead of ripped a second time.
- TV discs and Tom and Jerry discs still file when the whole disc is done, because their episode numbers depend on the disc being complete.

## [24.19.0] - 2026-12-20

### Added
- **"Wrong kind of disc?"** While a disc is being read or ripped, and after one is stopped or fails, you can tell Rip Station what the disc really is: one movie, several movies, or a TV show (with the show's name, season and disc number). It stops what it was doing, reads the disc again and rips it your way. It remembers your choice for that disc, and "Back to automatic" undoes it.

## [24.18.2] - 2026-12-20

### Fixed
- The 24.18.1 fix didn't catch the real Victini disc, because it looked for Blu-ray details that MakeMKV doesn't report that way. It now goes by the picture size (HD), so a Blu-ray named like a TV season that holds only movies is ripped as movies.

## [24.18.1] - 2026-12-20

### Fixed
- **A movie disc whose name looks like a TV season's** is ripped as movies again. Disc 10 of the Pokémon movie set calls itself "Pokémon Black and White Disc 1", so its two Victini movies were taken for eight episodes of the Black & White season. A Blu-ray with only movie-length videos is now treated as a movie disc, with a Pick button for each movie.

## [24.18.0] - 2026-12-20

### Added
- **Tom and Jerry: The Golden Era Anthology.** Its discs of cartoon shorts are now ripped one short at a time and filed under TV Shows as "Tom and Jerry", one season per year (Season 1940 to Season 1958). Each short gets its real name, like "Puss Gets the Boot", and the numbering carries on from disc to disc, so rip discs 1 to 5 in order. The extras disc goes into the show's Specials. Jellyfin has no online listing for these shorts, so Rip Station writes each name next to its file for Jellyfin to read. The disc's page shows which shorts it holds while it rips.
- In the Library's TV Shows tab, a show's specials are called "Specials" instead of "Season 0".

## [24.17.0] - 2026-12-20

### Added
- **The Library shows each movie's picture format.** Hovering over a movie in the Library now shows whether it is SDR, HDR10, HDR10+ or Dolby Vision, with the HDR10, HDR10+ or Dolby Vision logo above the sound logos on the poster (SDR has no logo, so it is written out), and in the movie's tooltip (for example "Dune (2021) · Dolby Vision · Dolby Atmos (TrueHD)"). It comes from what Jellyfin found in the file.
- **TV seasons show their picture and sound too.** In the Library's TV Shows tab, hovering over a season now shows the same picture and sound logos as the movies, and its tooltip lists them. A season shows what most of its episodes have.

## [24.16.1] - 2026-12-20

### Fixed
- **Two-movie discs without a "play all" title are ripped as two movies.** The Pokémon Diamond and Pearl M10-11 Blu-ray has just two movies (90 and 96 minutes) and no title that plays both, so Rip Station took it for one movie and ripped only the longer one. Two long titles like that can also be two cuts of the same film, so Rip Station now goes by the disc's name: when it says the disc holds several movies ("M10-11", "Movies 1-3", "Double Feature"), each one is ripped and you pick its name, as with Movies 1-3.

## [24.16.0] - 2026-12-20

### Added
- **Discs with several movies are ripped as separate movies.** The Pokémon Movies 1-3 Collection Blu-ray has each film as its own title plus one long title that plays all three back to back, and Rip Station used to rip that long one as a single 228-minute "movie". Now it spots a disc like that, rips each film on its own, and files each one in its own folder in Movies. While the disc rips, the page says how many movies it holds and shows a **Pick movie 1 / 2 / 3** button for each, so you can say which film each one is (your phone also gets an alert). If any are still unpicked when the rip ends, the disc waits under "could not be filed" with the same buttons, and it is filed as soon as the last one is picked. Your picks are remembered, so the same disc ripped again is named the same way.

### Fixed
- **The disc log link shows the whole log again.** When filing renamed a disc's log after the movie while the disc was still ejecting, the last few lines went into a second, nearly empty log, and the Disc logs page sometimes opened that one instead.

## [24.15.5] - 2026-12-18

### Fixed
- **Movies play their surround sound first.** Many DVDs list a stereo track before the 5.1 one, and Jellyfin played that stereo track by default (Face/Off did). Rip Station now makes the best surround track in the same language the one that plays first, leaving commentary tracks alone. Movies already on the NAS are checked once after the update, and any that started in stereo are switched; nothing else in the files changes.

## [24.15.4] - 2026-12-18

### Fixed
- **A movie you pick on the page now always shows as that movie in Jellyfin.** Face/Off was filed as "FaceOff (1997)" because the slash was dropped, and Jellyfin matched that name to a different 1997 film (Mighty Ducks: The First Face-Off). Now a slash between words becomes a space ("Face Off"), and when you pick a movie from the "Not this movie?" list its folder also carries the film's TMDB number (for example "Face Off (1997) [tmdbid-754]"), so Jellyfin knows exactly which film it is. The file inside keeps the plain name.

## [24.15.3] - 2026-12-15

### Fixed
- **A Pokémon disc whose label the drive can't read is no longer filed as a home video.** XY disc 6 came in with no readable label, and a DVD without shop copy protection and without a label looks like one you recorded at home, so it went to Home Stuff. Rip Station now checks the name stored on the disc too: if it names a TV season (here "Pokemon The Series: XY Disc 6 ok", season 17), the disc is ripped as that show. The stray "ok" at the end of these names is also ignored now when the label is missing.

## [24.15.2] - 2026-12-15

### Fixed
- **Pokémon XY discs are ripped as episodes, not as a movie.** XY disc 1 calls itself "Pokemon The Series: XY Disc 1 ok", and the stray "ok" at the end hid the season, so Rip Station took the disc's one long video for a movie called "Pokemon The". When the disc's own name doesn't say the season but its label does, Rip Station now goes by the label, so the disc is season 17 and its long video is cut into its episodes.

## [24.15.1] - 2026-12-13

### Fixed
- While ripping Indigo League disc 7, the page now says "season 1, disc 7" even though the disc's own label says disc 8.

## [24.15.0] - 2026-12-13

### Fixed
- **Indigo League discs get the right episode numbers.** VIZ's Indigo League set leaves out four episodes that were pulled from TV (18, 35, 38 and 65) and puts a few others out of order, so counting on from the last episode on the NAS gave the wrong numbers from disc 2 onwards. Rip Station now knows which episodes are on each of the 9 discs and names them to match Jellyfin.
- Indigo League disc 7, whose label says "Disc 8", is recognised as disc 7 by how many episodes it holds. The page says so while it rips.

### Added
- A way to renumber episodes that were filed with the wrong numbers. The 480p and 1080p files move together, and the Pokémon Queue and Jellyfin follow. Nothing is deleted, and if a rename would overwrite another file, nothing is changed.

## [24.14.5] - 2026-12-12

### Removed
- Rip Station no longer changes season posters in Jellyfin. Before, it gave every Pokémon season its DVD cover as the poster once, which could replace one you'd picked yourself. Now the posters are all yours to choose in Jellyfin. The DVD covers still show in Library > TV Shows.

## [24.14.4] - 2026-12-11

### Fixed
- Indigo League discs are now really cut into their episodes. 24.14.3 knew the disc was season 1 but still ripped its three videos as 3 long episodes, because it couldn't tell the episode length from the Pokémon episodes already on the NAS. A Pokémon disc whose videos are each a few 20-24 minute episodes is now always cut into those episodes.

## [24.14.3] - 2026-12-11

### Fixed
- Pokémon Indigo League discs, which read only "Pokemon Disc 1", are now known as season 1 discs. Before, Rip Station didn't know which season they were, so it took each of the disc's three videos (three episodes each) for a single episode. Now they're cut into their 9 episodes like the other Pokémon sets.

## [24.14.2] - 2026-12-09

### Fixed
- Discs labelled "Pokémon The Series: XY Kalos" are the XY Kalos Quest set, so they're now filed as season 18. Version 24.14.1 had put them in season 17 (XY) by mistake.

## [24.14.1] - 2026-12-09

### Fixed
- The Pokémon XY discs ("Pokémon The Series: XY Kalos D1") are now read as season 17 discs instead of a movie. These discs carry a short code after their name ("#6CFA"), which hid the disc number, and "XY Kalos" without "Quest" now means the XY set rather than XY Kalos Quest.

## [24.14.0] - 2026-12-08

### Added
- **Pokémon seasons in Jellyfin all have their DVD box cover as their poster.** Jellyfin picks season posters on its own, so the Pokémon seasons had pictures in all kinds of styles. Rip Station now gives each Pokémon season in Jellyfin the cover of its VIZ DVD set, the same one as in Library > TV Shows, and does the same for new seasons a minute after they're filed. Each season gets it once: if you change a season's poster yourself in Jellyfin, Rip Station leaves it.

## [24.13.3] - 2026-12-07

### Fixed
- A Pokémon season disc now shows that season's DVD cover while it rips (the same cover as in Library > TV Shows), instead of whatever picture a web search found for the disc's label. "Black & White V2" had been showing a big "V2" logo.
- A season disc no longer keeps a picture that was found while it was still mistaken for a movie.

## [24.13.2] - 2026-12-07

### Fixed
- **Pokémon discs that only say the season's name are filed as Pokémon episodes.** "Black & White V1" has no "Pokémon" on it, so Rip Station took it for a 2-hour movie called "Black & White V1". A label made of exactly a Pokémon season's name plus a volume or disc number (V1, Vol 2, D3, Disc 4) now counts as that season and disc: "Black & White V1" is season 14, disc 1, cut into episodes like the other season sets. "Rival Destinies V2" or "Diamond & Pearl D4" work the same way.

## [24.13.1] - 2026-12-07

### Fixed
- **Pokémon shows up once in TV Shows.** The empty "Pokémon" folder (with the accent) left from before 24.12.2 made the library show all 25 seasons a second time. Every Pokémon folder now counts as the same show.
- **The season on the drive gets its "Ripping" tag.** It didn't show in 24.13.0.
- **The box covers load much faster.** They come as 1-2 MB pictures each. Rip Station now keeps them as small pictures, which is about 25 MB less for a phone to load.

## [24.13.0] - 2026-12-07

### Added
- **TV Shows in the Library.** The Library now has two tabs, Movies and TV Shows. TV Shows lists every show on the NAS with its seasons. Pokémon shows all 25 seasons as the DVD sets, each with its own box cover and how many of its discs are ripped ("2 of 7 discs ripped", "All 6 discs ripped"), with a bar under it. Seasons you haven't ripped yet are greyed out and say how many discs they have, and the season in the drive says "Ripping". The top line adds it up, like "36 of 150 discs ripped · 6 of 25 seasons complete". Point at a season to see how many of its episodes are on the NAS.
- The disc and episode counts are those of the VIZ Complete Collection sets (Indigo League 9 discs and 78 episodes, Orange Islands 3 and 34, and so on). Discs ripped before Rip Station kept its history are worked out from the episodes on the NAS. The box covers are downloaded once and kept on the NAS.

## [24.12.2] - 2026-12-07

### Fixed
- **A disc labelled "Pokémon" (with the accent) goes into the same show as "Pokemon".** Rip Station dropped the é when looking for the show's folder, so "Pokémon Season 16 Disc 1" would have started a second Pokémon show next to the existing one. Accents now count as the plain letter when matching folders, for every show and movie.

## [24.12.1] - 2026-12-07

### Changed
- **Avatar and Korra seasons show just the book's name**, like "Book One: Water" or "Book Two: Spirits", without "Season 1 -" in front. Pokémon keeps "Season 9 - Battle Frontier".

## [24.12.0] - 2026-12-07

### Added
- **Seasons show their names in Jellyfin.** Pokémon seasons now read like "Season 9 - Battle Frontier" or "Season 11 - Diamond & Pearl: Battle Dimension", with nothing shortened, for all 25 seasons. Avatar: The Last Airbender ("Season 1 - Book One: Water") and The Legend of Korra ("Season 2 - Book Two: Spirits") get the same. Rip Station names a new season a minute after filing it (and again 5 minutes later), and checks once when it starts. Only the name changes: season numbers, episodes and the 1080p/DVD versions stay as they are. The name is locked so Jellyfin's refreshes keep it, and a season you've renamed yourself is left alone.

## [24.11.1] - 2026-12-07

### Fixed
- **VIZ Pokémon DVDs named like "VIZ_OI_Vol3" are filed under Pokémon.** Rip Station read "Vol3" as season 3 of a show called "VIZ OI". It now knows VIZ's codes: IL = Indigo League, OI = Orange Islands, JJ = Johto Journeys, JLC = Johto League Champions, MQ = Master Quest, and "Vol" is the disc number.
- **A disc whose videos all hold the same number of episodes is cut into episodes too.** "VIZ_OI_Vol3" has four 65-minute videos of 3 episodes each. Rip Station tells these apart from long episodes by the show's episodes already on the NAS: when those are about a third of each video's length, it cuts each video into 3.

## [24.11.0] - 2026-12-06

### Added
- **Season DVDs that keep a few episodes in each video are cut into episodes.** "Pokemon Orange Islands Disc 2" has three videos holding 4, 3 and 4 episodes. Rip Station used to rip only the middle one and file all 65 minutes of it as one episode. Now it rips all three and cuts each one at its chapter marks, so the disc comes out as 11 episodes.

## [24.10.3] - 2026-12-06

### Fixed
- **DVDs with one title per episode get every episode again.** "Pokemon Orange Islands Disc 1" has 11 episodes, but Rip Station picked only 2 and asked about the Play All (18%). DVDs number the parts of each title from 1 again, so different episodes looked like the same video and were counted as one. Now only Blu-ray parts are compared that way, and each disc's log lists every title with its length and parts.

## [24.10.2] - 2026-12-06

### Fixed
- **A season disc named like "Pokemon S8 Advanced Battle D1" is a TV show again, not a movie.** The "S8" before the season's name stopped Rip Station from seeing the season, so the disc was ripped as one long movie. Discs named this way are now cut into episodes and filed in that season (the disc that went into Movies was filed as Season 8 episodes with "File it as episodes").

## [24.10.1] - 2026-12-06

### Changed
- **The Upscaler page fits a phone much better.** The waiting episodes are folded into one line per season ("Season 9 · E35–E47 · 13 waiting"); tap it to see small episode buttons with an × to remove one. Finished episodes are folded the same way, with a button to upscale one again. Failed episodes are still shown in full at the top.
- The episodes being upscaled show what step they're on, with the percentage, speed and time left on a line under it (without the PC's name in front). On a phone the PC's numbers sit in 3 small columns instead of 6 big tiles.

### Fixed
- On a phone, the number of episodes on the Upscaler button at the top no longer spills over the buttons next to it. It's now a small badge on the button's corner, and the status ("Ripping", "Problem"...) has its own line under the buttons instead of being cut off.

## [24.10.0] - 2026-12-06

### Added
- **"Episodes at once" on the Upscaler page (1, 2 or 3).** Pick how many episodes the PC upscales at the same time. Choose 1 while you play games on the PC, so the graphics card has room. Lowering it stops the extra episode right away (it starts over later), and raising it starts another one on the PC within a minute. Pokémon Upscaler 1.4.0 follows this setting instead of its own config.json.

## [24.9.0] - 2026-12-06

### Added
- **Season discs that print the season's name instead of its number are recognized.** "Pokemon Johto Champions D1" is now season 4, disc 1 of Pokémon, and is ripped, cut into episodes and filed like the Battle Frontier discs. This works for every Pokémon season name from Indigo League to Ultimate Journeys (Orange Islands, Johto Journeys, Master Quest, Advanced, Diamond and Pearl, Black & White, XY, Sun & Moon...), with "D1" or "Disc 1" for the disc number.
- **"A TV season disc? File it as episodes"** in History, for a disc that went into Movies by mistake and whose name ends with a disc number. It moves the video back, cuts it into episodes at its chapter marks and files them in the right season. Pokémon DVD episodes go to the Upscaler too.

### Fixed
- **Upscaling with TensorRT no longer fails at the start of every episode.** The upscaler on the PC lost Rip Station's address as soon as TensorRT started, so each episode failed and fell back to Video2X. Short network hiccups while it reports progress no longer fail an episode either. Pokémon Upscaler 1.3.5.

## [24.8.1] - 2026-12-06

### Fixed
- **TensorRT upscaling now actually runs.** The newest VapourSynth (R82) no longer loads the TensorRT plugin, so the upscaler fell back to Video2X. It now uses VapourSynth R79, the last version that loads it, and reads the video with FFMS2. On the RTX 5080 it upscales at about 216 frames per second, up from 34 with Video2X. Pokémon Upscaler 1.3.4.

### Added
- **The Pokémon Upscaler updates itself.** When a new version of its script is copied to the PC, it restarts itself between episodes, so there's no need to run Install.cmd again.
- When the TensorRT check fails, the upscaler's log now says why: the graphics driver version, which plugins VapourSynth could load, and whether Video2X works on the same test clip.

## [24.8.0] - 2026-12-06

### Added
- **The Pokémon Upscaler can use TensorRT, NVIDIA's own engine for its graphics cards.** It runs the same Real-ESRGAN anime model, compiled for the RTX 5080, instead of Video2X's general-purpose engine. That should make upscaling several times faster, with the same look. The first time, the upscaler spends a few minutes preparing the graphics card and checks itself on a made-up 30-second clip; the log says how fast it is. If TensorRT ever fails, that episode is done with Video2X instead, so nothing gets stuck. It's the new `engine` setting in the upscaler's `config.json` (`tensorrt` or `video2x`). Pokémon Upscaler 1.3.0.

### Changed
- Upscaled episodes are now labelled with BT.709 colors, the standard for HD video, so every player shows the colors the same way.

## [24.7.0] - 2026-12-06

### Added
- **The Pokémon Upscaler can work on two episodes at the same time.** The graphics card was only about half busy with one, so the queue now gets through about 1.5 times as fast. The Upscaler page shows a progress bar for each episode being upscaled. It's the new `atOnce` setting in the upscaler's `config.json` (1 to 4, default 2). Pokémon Upscaler 1.2.0.

### Changed
- **Upscaled Pokémon episodes play at the original 24 frames per second.** The DVDs store the 24 fps animation as 30 fps TV video by repeating every fourth frame, which makes camera pans look slightly jerky. The upscaler now removes the repeats first, so pans are smooth and there are 20% fewer frames to upscale (faster again). Episodes upscaled before this keep 30 fps until you press "Upscale again". It's the `ivtc` setting (on by default).

### Fixed
- The PC's load and temperatures on the Upscaler page no longer blank out for a moment when a report arrives without them.

## [24.6.1] - 2026-12-06

### Fixed
- **A TV season disc now shows that season's own poster.** Rip Station used to show the show's main poster, so the Pokémon Battle Frontier discs (season 9) showed the much later *Journeys* artwork. It now uses the poster for the season on the disc, and falls back to the show's poster when that season has none.

## [24.6.0] - 2026-12-06

### Added
- **TV DVDs that keep all their episodes in one long video now work.** Some season sets (like the Pokémon DVDs) don't have a separate title for each episode: the whole disc plays as one long video, and the episodes are only chapter marks inside it. Rip Station used to stop with "Couldn't tell what to rip". Now it rips that one video and cuts it into episodes at the chapter marks, without re-encoding, so they're filed as normal episodes (and Pokémon episodes still go to the Upscaler). The Activity log shows how many episodes it found and how long each one is. If the chapters don't split into episodes of about the same length, the video is kept and nothing is guessed.

## [24.5.0] - 2026-12-05

### Changed
- **The format logos now live in their own `logos` folder** next to Rip Station instead of inside the page. They look the same as before. The page also loads faster, because the pictures are downloaded once and kept by the browser.
- **A logo that's missing shows as a plain text badge** (for example "DTS:X"), so Rip Station still works without any logo files. This is what lets Rip Station be shared publicly without the trademarked logos.

## [24.4.2] - 2026-12-05

### Changed
- **MakeMKV gets fresh key data for every disc**, not just the first disc of each day, as you asked. If an online check ever hangs, the stuck-read check still stops it.

## [24.4.1] - 2026-12-05

### Fixed
- **The daily MakeMKV online check could be used up by a restart.** Starting Rip Station counted as the day's online read even with no disc in the drive, so the next disc would have been read offline. Now the day only counts once a disc has actually been read with internet access.

## [24.4.0] - 2026-12-05

### Changed
- **MakeMKV gets fresh key data again.** To stop it hanging on internet lookups, Rip Station had kept MakeMKV offline since November 11, so it never downloaded the key data newer 4K discs need. The Hunger Games: Catching Fire 4K then wouldn't open on the NAS, while the same drive opened it on the PC after MakeMKV there downloaded its latest key data. Now MakeMKV goes online for the first disc of each day, and for the second try at any disc that wouldn't open. The second try also waits a little longer, so the drive has time to recover after a failed read.

## [24.3.2] - 2026-12-05

### Fixed
- **A 4K movie disc with lots of extras was ripped as a TV show.** The Hunger Games: Catching Fire 4K has 8 extras in 1080p that add up to 136 minutes, and the film itself runs 146 minutes. Rip Station took the film for a "Play All" of the extras and ripped the extras as episodes. A Play All now has to have the same picture as its episodes, so a 4K film is never mistaken for one, and the disc is ripped as the movie.

## [24.3.1] - 2026-12-05

### Fixed
- **A rip that was cut off no longer gets stuck when it starts again.** When Rip Station restarted in the middle of The Hunger Games, the half-written file stayed in the work folder. On the next try MakeMKV asked "already exists, overwrite it?" in Activity and waited for an answer forever, stuck at 0%. Now half-written files are cleared before a title is ripped (finished titles are still kept), and MakeMKV can never wait for an answer again.

## [24.3.0] - 2026-12-05

### Added
- **Sound in the Ripping Library.** Point at a movie in the Library (or tap it on a phone) and its poster shows the sound worth knowing about: Dolby Atmos (TrueHD), DTS:X or DTS-HD Master Audio, with the number of channels. The same is in the movie's tooltip. It is read from Jellyfin, so it covers every movie already ripped. Movies with none of the three show nothing.

## [24.2.2] - 2026-12-05

### Changed
- **The DTS:X and DTS-HD Master Audio logos you sent** are on the sound badges, in place of the old DTS logo with "HD MA" written next to it. Each has a version with white letters for the dark look and dark letters for the light look.

## [24.2.1] - 2026-12-05

### Changed
- **Only the sound you care about is shown.** The badges show Dolby TrueHD Atmos, DTS:X and DTS-HD Master Audio, the best of each when a disc has both kinds. Plain Dolby Digital, stereo and dubbed tracks (Spanish, French and so on) are no longer listed under them. A disc with none of the three shows no sound badge.

## [24.2.0] - 2026-12-05

### Added
- **"Not this movie?": pick the film yourself.** Under the movie's name while a disc rips there is a **Not this movie?** button. It opens a search (Jellyfin's film search, with posters and a line about each film); type the name, add the year if you know it, and tap the right film. Rip Station then shows that film's name, year and poster, and files the disc as `Name (Year)`. If the film isn't in the list, **Use "…" as typed** takes the name you typed. Films still in cinemas are marked and listed last.
- **Your pick is remembered for that disc.** Rip the same disc again and it is recognized as your pick straight away.
- **Change the movie of a disc that couldn't be filed.** The "could not be filed" note has a **Change movie** button too; after you pick, the disc is filed again under the new name.
- **The Blu-ray and DVD logos you sent.** A Blu-ray shows the Blu-ray Disc logo, and a DVD the DVD Video logo, on the strip across the top of the case and first in the row of badges, the way a 4K disc shows the Ultra HD logos.

### Fixed
- **The wrong film's poster for discs with a short title.** The poster search took the first film it found, and search sites list the newest, most popular film first, so The Hunger Games disc came up as The Hunger Games: Sunrise on the Reaping, which is still in cinemas. Now films too new to be on a disc are skipped, and a film with exactly the disc's title wins over one whose title only starts the same.
- **Pokémon Upscaler 1.1.1 (on the PC):** it stopped silently right after starting, before it ever checked in with Rip Station, so the Upscaler page showed the PC as not connected. The keep-the-PC-awake call was given a number Windows PowerShell can't pass, and that error ended the program. Fixed, and any unexpected error is now written to its log. The self test checks this step too.

## [24.1.1] - 2026-12-05

### Changed
- **The Pokémon Upscaler on the PC runs in the background with no window** (upscaler 1.1.0). Before, it ran in a PowerShell window, and closing that window stopped it. Now there is nothing on the PC to close by accident. Control it from the Upscaler page (Pause / Resume); Uninstall.cmd stops it for good. Run Install.cmd once more to switch to the new way.
- The Upscaler page says "not connected" when the PC hasn't checked in for 2 minutes, and the let-in request no longer points to a window on the PC.

## [24.1.0] - 2026-12-05

### Added
- **The Poké Ball shows wherever Rip Station recognizes Pokémon.** While a Pokémon disc rips, a Poké Ball appears on the disc case and under the disc's details, with a line saying whether the episodes will go to the Upscaler (DVD) or not (Blu-ray). The Upscaler button at the top and every episode on the Upscaler page carry it too. The picture is the one you sent, with its transparent background kept.

## [24.0.0] - 2026-12-05

### Added
- **Upscaler: Pokémon DVD episodes are upscaled to 1080p on the gaming PC.** A new **Upscaler** button at the top, next to Library and Activity, opens its own page. Every Pokémon episode ripped from a DVD (not a Blu-ray, and no other show) goes in its queue after it's filed. The Pokémon Upscaler program on the gaming PC (in E:\DVD Upscaler) takes one episode at a time: it deinterlaces it, upscales it with Real-ESRGAN on the RTX 5080, puts the DVD's sound, subtitles and chapters back, and sends it to the NAS.
- **Both versions are kept, and the upscale is the default.** Pokémon DVD episodes are now named by resolution: `Pokemon - S01E01 - 480p DVD.mkv`, with the upscale filed next to it as `Pokemon - S01E01 - 1080p Upscale.mkv`. Rip Station asks Jellyfin to show the two as one episode with two versions, and Jellyfin plays the 1080p one first. The DVD file is never changed.
- **Live progress on the Upscaler page:** the episode being upscaled, its progress, speed and time left, plus the PC's CPU load, graphics card load, temperature, power and video memory. Below that, every episode in the queue: waiting, done or failed, with Try again, Remove and Upscale again.
- **Pause and Resume.** Pause stops the PC right away (for example when you want to play a game); that episode starts over when you resume.
- **The PC is let in once.** The first time the Pokémon Upscaler starts, the Upscaler button shows a "!" and the page asks to let it in, with a code that matches the one on the PC. "Disconnect the PC" takes that back.
- **Look for episodes** finds Pokémon DVD episodes already on the NAS that aren't upscaled or in the queue.
- An episode that fails is tried once more; a PC that stops answering for 15 minutes gives its episode back to the queue. You get a phone alert when the whole queue is done, or when an episode fails.

## [23.4.0] - 2026-12-02

### Changed
- **When a disc has two cuts of the movie, Rip Station picks the one with the better sound.** Before, it always took the longest version. On the Fast & Furious 6 4K disc, that was the "extended" cut, only about a minute longer and with plain DTS 5.1, while the theatrical cut has DTS:X. Now it takes the theatrical DTS:X one and says why in Activity. If both cuts have the same sound, it still takes the longest. Commentary tracks and short bonus features don't count.

## [23.3.0] - 2026-12-02

### Changed
- **The best Dolby track and the best DTS track are both lit.** When a disc has both kinds of sound, for example Dolby TrueHD Atmos and DTS:X, both badges now light up, each showing the highest-end version on the disc. Before, only the disc's first track was lit. A disc with only Dolby tracks (like the Star Wars 4K discs) or only DTS tracks still shows just that one. Commentary tracks are never picked.
- **HDR10 shows while the disc rips.** MakeMKV doesn't name HDR10 in its disc info, so before this it only showed up when a title had finished. Every HDR Ultra HD Blu-ray carries HDR10, so a 4K disc now shows it from the start, and the finished file confirms it.
- **Dolby Vision is spotted on the disc when MakeMKV shows its extra picture layer**, so it can light up from the start too, next to HDR10. Otherwise it still appears once the title has finished ripping.
- The small line under the badges now says the formats are checked again in the ripped file when the title finishes (that is when the check happens).

## [23.2.1] - 2026-12-02

### Changed
- **Plain HDR10 gets the logo too.** A disc with ordinary HDR10 now shows the same colourful HDR logo as HDR10+, made from the file you sent with the "+" taken off so it reads "HDR10". Discs that really have HDR10+ keep the full logo with the "+", so you can still tell the two apart. Before, plain HDR10 only had Rip Station's own small icon.

## [23.2.0] - 2026-12-02

### Changed
- **The Ultra HD Blu-ray logo you sent** is on the strip across the top of the case for 4K discs, in white on black with its background removed, in place of the plain "4K Ultra HD" lettering.
- **The Ripping Library is hidden until you ask for it.** It no longer sits along the bottom of the page. Press **Library** at the top and it comes up as a sheet with every movie in a grid of posters, newest first, with the count. Close it with the X, Escape or a click outside. The rip now has the whole page to itself.

## [23.1.1] - 2026-12-02

### Fixed
- A small timer added with the Ripping Library could keep Rip Station's own checks waiting five minutes before they finished. Nothing you would notice on the page.

## [23.1.0] - 2026-12-02

### Added
- **Ripping Library**, in place of "Ripped lately": a row along the bottom with every movie you have ripped, newest first, with its poster, name and year, and a count. Scroll it sideways with the mouse wheel, a swipe, or the two arrows. The list and posters come from Jellyfin, so it also has the movies ripped before Rip Station kept a history. If Jellyfin isn't connected it lists the folders in Movies without posters.
- **The 4K Ultra HD icon you sent** is now the icon on the browser tab and the mark at the top left, in place of the plain disc.

### Changed
- **A new case and disc.** The cover is now a disc case like the ones on your shelf, with a strip across the top that says what it is (4K Ultra HD in black, Blu-ray in blue, DVD in grey), a spine and a faint reflection. The disc slides out from behind it instead of sitting on top of the artwork. It is a picture disc: the film's art is printed on it and turns slowly while light sweeps across. Progress runs down the disc's free edge, from the top at 0% to the bottom at 100%.
- **Sharper posters.** New rips get their poster through Jellyfin's film search, which has large ones, before falling back to Wikipedia's small pictures. Posters already saved are not replaced.

## [23.0.1] - 2026-12-02

### Added
- **The DTS:X logo**, from the file you sent, with its white background removed. DTS:X tracks now show it (white lettering on the dark page, black on the light one); other DTS tracks keep the DTS logo.

## [23.0.0] - 2026-12-02

### Changed
- **A whole new look: the screening room.** The page is rebuilt around the film in the drive.
  - **The film fills the room.** Its poster, far out of focus, is the backdrop of the whole page, slowly drifting, with a little film grain over it. When the drive is empty, the last film you ripped leaves a faint glow.
  - **The page takes the film's colour.** One colour is picked from the poster and used for the progress ring, the badges and the highlights, so every film looks different. Without a poster it is the usual amber. Red is kept for problems, so a red poster gives a warm orange-red.
  - **The case and the disc.** The cover stands large on the left with the disc spinning in front of it, and a ring around the disc fills as the rip goes.
  - **Big title, poster-style facts.** The title is large, and the facts under it (length, size, where it goes) are set like the small print at the foot of a film poster.
  - **Everything floats on frosted glass:** the buttons, notices, settings and messages.
  - **Activity, History and Duplicates are in a drawer.** Press **Activity** at the top to slide it in from the right; press the X, Escape or anywhere outside to close it. The rip gets the whole screen the rest of the time.
  - **Titles list only when needed.** A film with one title shows just the big percentage. Discs with several titles (TV episodes, family clips) show the list in a glass panel, in place of the "Ripped lately" row.
  - "Ripped lately" is one row of covers along the bottom.
- Light mode is kept and follows the same design.

### Added
- **The real format logos**, from the image files you sent: 4K Ultra HD, Dolby Vision, HDR10+, Dolby Atmos and DTS. They show in the badges under the title, in versions made to be clearly visible on both the dark and the light page (white lettering on dark, black on light). Formats you sent no logo for (plain HDR10, Dolby Digital, 1080p and others) keep Rip Station's own small icons.
- **HDR10+ is now detected** in the finished file, so the HDR10+ logo can light up. Before, such a disc showed as plain HDR10.

## [22.1.0] - 2026-12-02

### Added
- **Format badges.** The picture and sound formats of the disc being ripped now show as lit badges, like the indicators in an AV receiver's display: 4K (or 1080p), Dolby Vision with its profile, HDR10, and the main audio track (for example Dolby TrueHD Atmos 7.1 or DTS:X 7.1) with a "Lossless" mark when it is. Each kind has its own small icon: picture size, HDR, Dolby sound, DTS sound and other sound. The icons are Rip Station's own drawings, not the companies' logos. The disc's other audio tracks sit underneath as unlit badges, and the codec, frame rate and subtitle count are in the small line below.
- **Ambient light.** While a film is in the drive, the page is lit by its poster, far out of focus, the way a TV lights a dark room. When the drive is empty, the last film you ripped leaves a faint glow.

### Changed
- The big percentage shows the whole number large and the decimals small (37.42%), so it reads at a glance.
- The progress bar of the title being ripped is a little thicker, glows, and has a moving sheen.
- The poster in the drive has a glossy case highlight, and the covers under "Ripped lately" have a case edge and lift when you point at them.

## [22.0.2] - 2026-12-02

### Fixed
- After a title failed, the slower second try started one second later, while the drive was still recovering, and MakeMKV gave up at once with "Failed to open disc". That counted as a failed try, so the disc was given up on without ever really being read slowly (this happened to Revenge of the Sith). Now Rip Station waits until the drive says the disc is ready, plus 15 seconds, before the next try, and if MakeMKV still can't open the disc it waits and starts that same try again instead of counting it.

## [22.0.1] - 2026-12-02

### Fixed
- Right after a rip started, the percentage jumped to 20-25% and then fell back to 0%. That was MakeMKV scanning the disc again before it starts saving, not the rip itself. Now the page stays at 0.00% and says "Scanning the disc before saving" until MakeMKV starts writing the file, and the time left and speed start counting from there.

## [22.0.0] - 2026-12-02

### Changed
- **Rip Station now works with Jellyfin instead of Plex.** Everything on the page and in phone alerts says Jellyfin, and Settings has a **Connect to Jellyfin** button in place of the Plex one. It shows a 6-digit code: approve it in Swiftfin (Settings, then Quick Connect) or on the Jellyfin web page (your profile, then Quick Connect), signed in as your administrator. After that, Rip Station asks Jellyfin to look for new files right after every disc is filed, so new movies, episodes and home videos show up within a minute or two. Settings warns you if the approval came from a user who isn't an administrator, or if the login stops working.
- **Editions are named the Jellyfin way:** a disc marked Extended or Director's Cut is now filed as `Gladiator (2000) - Extended Edition.mkv` instead of `{edition-Extended Edition}`, which only Plex understood. Two-disc movies (Lord of the Rings, The Hobbit) are named the same way. Movies already on the NAS are not renamed.
- **Ripping progress shows two decimals** (0.30% instead of 0%), on the big number, on each title and in the browser tab, so you can see a rip creeping forward or stuck.

### Removed
- Connect to Plex, the Plex scan after a movie is filed, and the Plex series catch-up. The old `data/plex.json` and `data/series-refreshed.json` are no longer used and can be deleted.

## [21.5.2] - 2026-12-02

### Fixed
- The format check of a title's file could read a file that was only partly written and replace the disc's correct formats with a wrong, incomplete one (on Revenge of the Sith it showed no picture and one Dolby Digital Plus track). Now the check is only trusted when it finds the picture and all the audio tracks; otherwise it tries again further into the file, and once more when the title is finished.
- Audio channels showed as "5.1(side)". They now show as "5.1".
- MakeMKV's messages appeared twice in each disc's log.

## [21.5.1] - 2026-12-02

### Fixed
- The video and audio formats under the disc's name were squeezed into a narrow column, a few words per line. They now run across the full width.

## [21.5.0] - 2026-12-02

### Added
- **Video and audio formats on the page while a disc rips.** Under the disc's name you now see the picture (for example 4K, HEVC 10-bit, Dolby Vision profile 7 + HDR10, 23.976 fps), the audio tracks (for example Dolby TrueHD Atmos 7.1 · English, then the others) and how many subtitle tracks there are. It starts with what the disc reports, then checks again in the ripped file itself a few seconds into each title, which is the exact answer, including Dolby Vision and HDR10. The formats also go into the disc's log.

## [21.4.0] - 2026-12-02

### Added
- **A log for every disc.** Everything that happens to one disc now also goes into its own log file: reading it, which titles were picked, every message from MakeMKV (read errors included), and filing it. When a movie is filed, its log is renamed after the movie, for example `2026-12-02 11.05.12 Avengers Infinity War (2018).log`. The logs are in `docker/ripstation/data/logs/discs` on the NAS.
- **See the log** link on each entry in History, which opens that disc's log.
- **Logs per disc** link in the Log tab, next to "Open the full log": a list of every disc's log, newest first.

## [21.3.0] - 2026-11-17

### Removed
- **Studio collections**, at your request. Rip Station no longer adds movies to studio collections like Pixar, DreamWorks or Universal, and the "Studio collections" setting is gone. The existing studio collections were deleted from Plex. Plex's own series collections (Cars, Shrek, Harry Potter, ...) are untouched, and Plex groups movies on its own as before.

### Kept
- Connect to Plex, the immediate Plex scan after a movie is filed, and the series catch-up: an older movie joins its series collection when the next movie in the series arrives, as Shrek did. Rip Station only asks Plex to refresh; it never adds or removes collections itself.

## [21.2.2] - 2026-11-16

### Changed
- Studio collection messages on the Rip Station page now name the movies. For example: "Added Shrek Forever After to the DreamWorks collection in Plex" and "Made the Illumination collection in Plex for Despicable Me". The old "Added to the DreamWorks collection (1 movie)", shown right after Despicable Me was filed, looked as if Despicable Me had gone into DreamWorks. It had gone into Illumination.

## [21.2.1] - 2026-11-16

### Fixed
- An older movie now joins its series collection when a later movie in the series is added. Plex only makes a series collection once it has two movies, so Shrek (2001) wasn't in the Shrek Collection when Shrek 2 arrived. Studio sorting had also locked each movie's collection list, which stopped Plex from adding it later. Studio sorting now leaves the list unlocked; Plex keeps the studio collections on a refresh. After a movie is filed, Rip Station asks Plex to refresh older movies whose title matches a series collection they aren't in, at most once a day per movie, and Plex decides whether they belong.

## [21.2.0] - 2026-11-16

### Added
- **Studio collections for the big live-action studios:** Amazon MGM (MGM, United Artists, EON), Warner Bros. (including New Line), Universal, Paramount, Sony Pictures (Columbia, TriStar, Screen Gems), 20th Century and Lionsgate.
- **A whole series goes to its studio.** Plex often credits a production company instead of the studio, so a series can be split across several names. Now the whole series follows the studio most of its movies belong to: all 8 Fast & Furious films go to Universal, all 5 Bond films to Amazon MGM, and Pirates: At World's End joins the other Pirates films in Disney. On a tie the series goes to both, like Transformers in DreamWorks and Paramount.

## [21.1.1] - 2026-11-16

### Changed
- Studio collections are now normal Plex collections instead of smart ones. Plex tucks normal collections away when you browse Movies, but not smart ones, so before this WALL·E or Kung Fu Panda still showed up loose even though they were in Pixar and DreamWorks. Now every movie from a studio on the list sits inside its studio collection, and in its series collection too, like Cars in both "Pixar" and "Cars Collection".
- Movies credited to Pacific Data Images, DreamWorks' animation partner on Shrek, go into DreamWorks.

## [21.1.0] - 2026-11-16

### Added
- **Studio collections in Plex.** When the first movie from a studio like Pixar, DreamWorks, Marvel, Disney, Lucasfilm, Illumination, Studio Ghibli, Sony Pictures Animation, Blue Sky, Laika, Aardman or Warner Bros. Animation is added, Rip Station makes a collection for it in Plex. These are smart collections, so later movies from that studio join on their own. Both DreamWorks names (Animation and Pictures) go into one "DreamWorks" collection.
- A collection is made only once. If you delete one in Plex, it stays deleted.
- After a movie is filed, Rip Station asks Plex to scan right away, so new movies show up within a minute or two instead of up to 15.
- **Settings, then Plex:** "Connect to Plex" shows a 4-letter code to enter at plex.tv/link. Your Plex login stays on the NAS and is never stored anywhere else. Once connected, "Studio collections" can be switched on or off, and there's a Disconnect link.

## [21.0.3] - 2026-11-16

### Fixed
- Discs that carry the year in their own title, like "How to Train Your Dragon (2025)", now use that year. Before, the Wikipedia lookup searched the whole title including "(2025)", found nothing, and the movie had no year. That's why 21.0.2 still held the live-action How to Train Your Dragon in Needs review.
- Such a disc is no longer filed with the year twice, as in "Name (2025) (2025)".

## [21.0.2] - 2026-11-16

### Fixed
- A remake can now be filed next to the original. The live-action How to Train Your Dragon (2025) was held in "Needs review" with "A folder for this movie already exists" because the animated one (2010) was already in Movies. The duplicate check now counts a folder with a different year as a different film. Ripping the same film twice is still caught.

## [21.0.1] - 2026-11-16

### Fixed
- Movies that were remade under the same name get the right year. How to Train Your Dragon (2010) and How to Train Your Dragon 2 (2014) were filed as 2025 and 2027, the years of the live-action remake and its sequel, so Plex matched them to the live-action films and put them in a "Live-Action" collection until they were fixed by hand. Rip Station now compares the disc's running time with each version's, and skips films that haven't come out yet.
- If the running time still can't tell two versions apart, a warning appears on the page so you can check the year in Plex.

## [21.0.0] - 2026-11-14

First release from GitHub. It's the same code that has run on the NAS since Nov 14, 16:08.

### Changed
- The disc check every 2 s no longer runs `blkid` while the same disc stays in. It uses the drive status call and the sysfs size and remembers the label, so a waiting drive can spin down.
- Version numbers now use `MAJOR.MINOR.PATCH`. The settings footer shows `v21.0.0` once Rip Station is next restarted.

---

Releases before 21.0.0 used plain numbers and were not kept in git. Their notes come from the project notes.

## v20 (Nov 14, 2026)
- Cool-down between long rips: after a rip longer than 20 min, the next disc waits (default 20 min). The page shows "Cooling down" with a "Start now" button (`force`).
- Settings, then Cool-down: Off / 10 / 20 / 30 min (`cooldown`). The end of the last long rip is kept in `data/last-long-rip.json`.

## v19 (Nov 14, 2026)
- Slow reading also sends SCSI SET STREAMING (SG_IO), and adds a MakeMKV `speed_<vendor_product_rev_extra_serial>` entry built from the drive's INQUIRY data.

## v18 (Nov 14, 2026)
- Careful reading: a failed title is retried up to 3 times, at full speed, then 9 MB/s, then 6 MB/s.
  - Slow reading sets MakeMKV `speed_<drive>` and `io_ErrorRetryCount = "16"`, and calls CDROM_SELECT_SPEED. Everything is restored after the title.
- A disc that fails is remembered in `data/careful-discs.txt` and read slowly from the start next time.
- New setting, Reading: Full speed / Always slow (`readspeed auto|careful`).
- `(Extended)` / `(Director's Cut)` in a disc name becomes a Plex edition tag, and the year is looked up without it.
- Join and converter progress is read from the size of the output file.

## v17 (Nov 13, 2026)
- Two-disc movies switch: disc 1 is held (`data/twodisc.json`), disc 2 is joined to it with mkvmerge append, checked, and filed as `Name (Year) {edition-...}.mkv`.
- "File it on its own" (`twodisc-release`). A track mismatch refuses the join and keeps both halves.

## v16 (Nov 12, 2026)
- "Apple TV version" of 4K Dolby Vision profile 7 movies (`dv-convert`): dovi_tool converts DV 7 to 8.1, mkvmerge rebuilds the file, and the result is checked against the original.

## v15 (Nov 12, 2026)
- New page design: graphite and amber, Archivo type, Phosphor icons, a spinning disc that fills as it rips, a "Ripped lately" shelf, settings behind the gear, the PIN asked in the page, and a second tap instead of pop-up confirmations.
- Duplicates tab for Home Stuff (`/api/dupes`, `dupes-*` commands). Extras move to `_Duplicates` with a put-back list.

## v14 (Nov 12, 2026)
- Movies filed as `Name (Year)` with the year from Wikipedia.
- Home-recorded DVDs reported as DVD-ROM are spotted by having no CSS. Non-English disc labels are kept.
- "Stop & eject" button. A stuck-read watchdog. Bad spots are tried twice, then skipped.
- "Move to Home Stuff" in History.

## v13 (Nov 11–12, 2026)
- Family discs go to Home Stuff: DVD±R/RW, Video CD, DVD-recorder discs, data discs and music CDs (FLAC, MusicBrainz).

## v1–v12 (Nov 2026)
- The first versions ran on the Windows PC. From Nov 11 it moved into Docker on the NAS.
