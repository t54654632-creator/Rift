# Rift v8.2.25 — Актуальная база (Baseline) и сводка патчей v8.2.16–v8.2.25

> **Правило работы с патчами:** начиная с **`v8.2.25`**, этот срез является единой точкой отсчёта (clean baseline).
> Прошлые патчи (`v8.2.15` и ниже, а также промежуточные `v8.2.16`–`v8.2.19`) **не подтягивать и не накатывать повторно** — все их изменения уже объединены в текущем коде. Все следующие обновления строить строго поверх `v8.2.25`.

---

## 1. Текущая версия и синхронизация билда

* **Версия приложения (`config.py` → `APP_VERSION`):** `8.2.25`
* **Android (`android/app/build.gradle.kts`):** `versionCode = 845`, `versionName = "8.2.25"`
* **Android User-Agent (`MainActivity.kt`, `RiftPlaybackService.kt`):** `RiftAndroid/8.2.25`
* **Веб-шаблон (`web/templates/player.html`):** `v8.2.25`
* **Стек:** Python (Flask + Waitress + SQLite + PyWebView/WebView2 на Windows), Android (Kotlin + WebView + Chaquopy Python 3.12 + MediaSession/ForegroundService), Vanilla JS/CSS.
* **Источники:** Яндекс Музыка (320 кбит/с по токену), SoundCloud (без токена, 4-уровневый fallback), YouTube Music (без токена), локальная офлайн-папка (`offline_music/`).

---

## 2. Объединённые патчи (`v8.2.16` → `v8.2.25`)

### `v8.2.16` — Оптимизация CPU и RAM (Windows WebView2 + GPU-рендер)
* **`rift_desktop.py`:**
  * Добавлен `_empty_ws(proc_handle)` с приоритетом `K32EmptyWorkingSet` и фолбэком на `SetProcessWorkingSetSize`.
  * Фоновый триммер памяти `rift-ram-trimmer` запускается каждые **75 сек** с обходом дочерних процессов WebView2 (`include_children=True`).
  * Добавлены флаги WebView2: `--process-per-site`, `--renderer-process-limit=1`, `--js-flags=--max-old-space-size=96`, `--disk-cache-size=20971520`, `--media-cache-size=12582912`, `--disable-speech-api`.
* **`web/static/css/player.css` и `web/static/js/player.js`:**
  * Прогресс-бар и буфер (`.prog-fill`, `.prog-buf`) переведены с `width` на GPU `transform: scaleX(...)` (`_visibleWaveformIds()`, `paintWaveform()`, `paintBuffered()`).
  * Отрисовка прогресса выполняется только для видимого в данный момент контейнера (`waveform-stage`, `waveform-mobile` или `waveform-desktop`).
  * Экран `.ym-stage` изолирован через `contain: strict` и `visibility: hidden` в закрытом состоянии.

### `v8.2.17` — Статистика треков и компактное меню `⋮`
* **`rift.py`:**
  * Добавлен эндпоинт `GET /api/track/stats/<track_id>` (кэш `track_stats_v1:*`, прослушивания, лайки, репосты, год, жанр, битрейт).
  * Добавлены утилиты `_parse_compact_count()`, `_enrich_sc_tracks_stats()` (батч-обогащение SC через `api-v2/tracks?ids=...`), `_attach_ytm_inline_views()`, `_fetch_yt_watch_likes_and_views()`.
* **`web/templates/player.html`, `web/static/css/player.css`, `web/static/js/player.js`:**
  * Строка трека упрощена до 6 колонок на ПК и 5 на мобильных; второстепенные действия перенесены в контекстное меню `⋮` / ПКМ (`#track-menu-sheet`, `#track-menu-backdrop`).
  * Реализованы `openTrackMenuForTrack()`, `runTrackMenuAction()`, `playNextInQueue()`, `addTrackToQueueEnd()`, `fetchTrackStats()`, `loadCurrentTrackStats()`, `renderStageStatsRow()`.
  * Инлайн-статистика (`▶` / `♥`) отображается в списке на ПК, внутри меню `⋮` и под названием трека в `Stage`.

### `v8.2.18` — Фикс нижней панели плеера, HD-обложки и максимальный битрейт
* **`rift.py`:**
  * Добавлена функция `_extract_stream_info_hq()` — для Яндекс Музыки выбирает поток с максимальным `bitrate_in_kbps` (приоритет MP3 320 кбит/с).
  * Добавлена `_sc_fmt_rank()` в `_sc_ytdlp_stream_fallback()` — выбирает максимальный битрейт SoundCloud.
  * В `_build_image_fallback_urls()` добавлен апскейл обложек: Google/YTM (`=w544-h544-l90-rj`), SoundCloud (`-t500x500.`), Яндекс Музыка (`/400x400`).
* **`web/templates/player.html`, `web/static/css/player.css`, `web/static/js/player.js`:**
  * Исправлена сетка `.player-bar` (`minmax(310px, 440px) minmax(260px, 1fr) minmax(200px, 245px)`), задан `.np-meta { min-width: 135px; }` и компактный блок `.np-actions`, чтобы название трека, артист и источник никогда не схлопывались.

### `v8.2.19` — Плотный фон меню `⋮`, фикс обрезки и RU/EN хоткеи
* **`web/static/css/player.css`:**
  * Меню `.track-menu-sheet` получило плотный непрозрачный фон (`#11121a` в OLED, `#0b0b10` в Тёмной) без `backdrop-filter` и компактные отступы пунктов, чтобы список помещался без просвечивания и обрезки.
* **`web/static/js/player.js`:**
  * В `openTrackMenuForTrack()` добавлена функция `placeMenu()`: сбрасывает `scrollTop = 0`, раскрывает меню вверх над кнопкой у нижнего края экрана и пересчитывает координаты повторно после асинхронной загрузки статистики.
  * Буквенные хоткеи переведены на физические коды клавиш `e.code` (`KeyM`, `KeyL`, `KeyE`, `KeyD`) с игнорированием модификаторов `Ctrl`/`Alt`/`Meta`, чтобы работать одинаково на русской и английской раскладках.
  * Клавиша `Esc` закрывает меню `⋮`, боковую шторку, `Stage` и все модальные окна (включая `modal-wifi-sync` и `modal-import-url`).

### `v8.2.20` — Реальная длительность YTM вместо `0:00` и видимые лайки
* **`rift.py`:**
  * Добавлена `_fill_missing_ytm_durations(tracks, songs_browse_id, max_song_lookups)`: добирает нулевые длительности YTM-треков каскадом: кэш/SQLite → плейлист топ-треков артиста (`songs.browseId`) одним запросом → параллельный `get_song()`. Подключено в `api_artist`, `api_home` и `api_album`; обновлены ключи кэша (`artist_v88`, `album_v88`, `home_feed_v2`).
  * Добавлен эндпоинт `POST /api/track/duration` для сохранения реальной длительности, полученной браузерным `<audio>`.
* **`web/static/js/player.js`:**
  * Добавлена `fmtTrackDur(sec)` — показывает `—` вместо `0:00`, если длительность ещё неизвестна.
  * В обработчике `loadedmetadata` реальная длительность трека автоматически подставляется в `state`, обновляет `.tr-dur` в DOM и сохраняется через `/api/track/duration`.
* **`web/static/css/player.css`:**
  * Добавлен `.tr-dur.dur-empty { opacity: 0.42; }`.
  * Кнопки лайков (`.tr-act-btn.liked`, `.card-like-fab.liked`, `.btn-ghost.liked-btn`) переведены на `var(--accent-nav, var(--accent))`, чтобы сердечки не сливались с фоном при тёмном кастомном акценте.

### `v8.2.21` — Идеальный круг Play, возврат дизлайка и 4 фичи плеера в `⋮`
* **`web/templates/player.html` и `web/static/css/player.css`:**
  * Кнопка Play в `Stage` (`.ym-stage-play`), нижней панели и мобильном плеере защищена от сжатия (`flex-shrink: 0`, `min-width/height`, `aspect-ratio: 1 / 1`).
  * Панель управления `Stage` разделена на 2 аккуратных ряда: транспорт (`.ym-stage-btns`: `Shuffle`, `Prev`, `Play`, `Next`, `Repeat`) и действия (`.ym-stage-sub-btns`: `Дизлайк`, `Лайк`, `Плейлист`, `Офлайн`, `⋮`).
  * 4 инструмента справа в плеере (`Таймер сна`, `Эквалайзер (EQ)`, `Экран с текстом (Stage)`, `Боковая шторка текста`) убраны в отдельное компактное меню `⋮` (`#btn-player-tools`) рядом с `Очередью` и громкостью.
  * Кнопка **Дизлайк (`👎`)** возвращена на нижнюю панель плеера (`#btn-np-dislike`) и в строки треков (`.tr-dislike-btn` рядом с лайком).
* **`web/static/js/player.js`:**
  * Добавлены `openPlayerToolsMenu()`, `runPlayerToolAction()`, `getSleepTimerLabel()` и `updatePlayerToolsBadge()` для меню инструментов `⋮` (таймер сна переключается прямо внутри меню с живым счётчиком минут).
  * Добавлена безопасная проверка `?.` для скрытых кнопок `#btn-lyrics` / `#btn-queue`.

### `v8.2.22` — Фикс паузы/включения экрана Android, поиск без цензуры (без VPN) и похожие исполнители
* **Android (`MainActivity.kt`, `RiftPlaybackService.kt` + `web/static/js/player.js`):**
  * `KeepAliveWebView`: удерживает `View.VISIBLE` при блокировке/включении экрана, не давая Chromium WebView сбрасывать `<audio>`.
  * `RiftPlaybackService.updateNowPlayingDirect()`: прямое обновление сервиса внутри процесса без `BackgroundServiceStartNotAllowedException` на Android 12–16.
  * 5-минутный буфер `WakeLock` на паузе + `BroadcastReceiver` на `ACTION_SCREEN_ON` / `ACTION_USER_PRESENT` + `window.riftOnAppResume()`.
  * В `player.js` добавлены `state.userPaused`, `state.lastKnownPos` и `resumeOrReconnectPlayback()`: пауза никогда не вызывает автопропуск по `audio.error`, а снятие с паузы бесшовно восстанавливает поток на той же секунде.
* **Поиск незацензуренных версий без VPN (`rift.py`, `player.js`, `player.html`, `player.css`, `config.py`):**
  * Добавлены прямые открытые MP3-зеркала, работающие в РФ без VPN (`rus.hitmotop.com` / `mp3.hitmo.net`, `muzofond.fm`, `mp3party.net`, источник `free`, бейдж `БЕЗ ВПН`) + поддержка стриминга, перемотки, лайков, плейлистов и офлайн-сохранения.
  * Добавлен эндпоинт `GET /api/track/uncensored`, вкладка поиска **`🔓 Без цензуры`** и пункт **`Найти без цензуры (без VPN)`** в меню `⋮` любого трека.
  * Умный генератор вариантов запроса (`_build_uncensored_query_variants`) распознаёт строчки и опечатки (напр. «В мой траве 25 тгк», «Люби меня как Троеточие»), а ранжирование (`_score_uncensored_candidate`) поднимает оригиналы без цензуры выше `clean`/`минус`/`sped up`.
* **Похожие исполнители у всех авторов (`rift.py`):**
  * Добавлен `_enrich_similar_artists()` — заполняет блок «Похожие исполнители» на страницах всех артистов (ЯМ, YTM, SoundCloud): нативный `related` YTM + `artists_brief_info().similar_artists` и волна артиста в ЯМ (работает без VPN) + соавторы (фиты) из треков артиста.

### `v8.2.23` — Быстрая загрузка треков и снижение нагрузки на ЦП при старте/тексте
* **Ускорение старта треков (`rift.py`, `web/static/js/player.js`):**
  * Пул потоков Waitress увеличен с `6` до `16` — long-poll соединения Островка и фоновые запросы больше не ставят `/api/stream` в очередь.
  * Добавлена дедупликация извлечения `extract:<tid>` в `_extract_stream_info_hq()`, tee-кэш для `Range: bytes=0-`, первый чанк `16 КБ`, `POST /api/prefetch/batch` с учётом Shuffle (`getUpcomingTracks`) и ранний прогрев URL по `onpointerdown`.
  * В `playIndex()` запуск `audio.src`/`audio.play()` вынесен в самый верх до записи истории, расчёта цвета и статистики.
* **Снижение нагрузки на ЦП (`player.js`, `player.css`, `rift_desktop.py`, `island.js`):**
  * `syncKaraokeLyrics()` переведён на бинарный поиск и O(1)-обновление 3–4 строк из кэша DOM-узлов; `scrollChildToCenter()` использует `offsetTop` (0 layout thrashing).
  * С `.ym-stage-lyrics-col` сняты `mask-image`, `text-shadow` и покадровая анимация `ymWordPop`; `backdrop-filter` облегчён до `8px`.
  * В `loadLyricsDrawer()` добавлены debounce `260 мс` и `AbortController`, локальный пересчёт оценочных таймингов и параллельный поиск NetEase + Genius; `loadCurrentTrackStats()` отложен на `2.8с` и работает только при открытом `Stage`.
  * В `rift_desktop.py` убран периодический `K32EmptyWorkingSet` каждые 75с (оставлен только при сворачивании), V8 heap поднят до `192 МБ`, прогресс Островка переведён на GPU `scaleX`.

### `v8.2.24` — Мгновенный старт SoundCloud через Zapret (прямой progressive MP3 + потоковый HLS)
* **Прямой резолвер SoundCloud API-v2 (`rift.py` → `_sc_direct_api_v2_stream`):**
  * В `_extract_stream_info_hq()` для `sc_*` добавлено прямое извлечение через `api-v2.soundcloud.com` со свежим `client_id` и `track_authorization` без ожидания протухших токенов и отката на `yt-dlp`.
  * Строгий приоритет формата: **прямой `progressive MP3` (1 HTTP-соединение вместо 50 кусков HLS)** → `HLS MP3` → `HLS AAC/Opus`; аналогичный приоритет применён в `_sc_ytdlp_stream_fallback()`.
* **Потоковый старт HLS с 1-го сегмента (`api_stream`, `_download_hls_segment_fast`):**
  * Если у трека SC доступен только HLS, `api_stream` больше не ждёт загрузки всех 30–85 кусков: звук стартует сразу после 1-го сегмента (~0.4–1с), остальные куски докачиваются скользящим окном из 4 потоков впереди и автоматически сохраняются в кэш для мгновенной перемотки и повтора.
  * Таймаут одного сегмента снижен с `(10, 25)` до `(4, 7)` сек, манифеста — до `(4, 8)` сек.

### `v8.2.25` — Стабильность стриминга (докачка, 3 попытки, watchdog), качество 128/192/320k и лёгкие меню
* **Неубиваемый стриминг (`rift.py`, `web/static/js/player.js`):**
  * В `api_stream` реализована **автоматическая серверная докачка с байта обрыва (`Range: bytes=<offset>-`)** до 3 раз при разрыве соединения (4G+ / VPN) + до 3 попыток на каждый HLS-сегмент.
  * В `player.js` увеличено число переподключений до **3 попыток** с откатом (0.5с / 1.2с / 2.2с) и **точным продолжением с сохранённой секунды** (`reconnectCurrentTrackAtPos`) вместо сброса трека в начало.
  * Добавлен **watchdog на 9 секунд** (`waiting` / `stalled`): если буферизация зависла без явной ошибки, плеер сам переподключает поток в ту же позицию.
* **Выбор качества звука (`Авто / 128 / 192 / 320 кбит/с`) и диагностика сети (`rift.py`, `player.html`, `player.js`):**
  * Добавлена настройка `audio_quality` (в `ui_settings.json`, настройках и меню инструментов `⋮`), реально выбирающая битрейт в ЯМ, SoundCloud и экономичном режиме 128k для YTM.
  * Добавлен эндпоинт `GET/DELETE /api/diagnostics/network` и журнал сетевых событий/восстановлений в настройках (`Сеть`).
* **Улучшенные и менее нагруженные меню (`player.html`, `player.css`, `player.js`):**
  * **Настройки (`#modal-settings`)** пересобраны в 4 чистые вкладки (`Звук` · `Вид` · `Источники` · `Сеть`) вместо одной длинной простыни.
  * **Контекстное меню трека (`⋮`)** облегчено: 4 частых действия (`Следом`, `Плейлист`, `Скачать`, `Дизлайк`) вынесены в компактную верхнюю сетку иконок, убрано визуальное загромождение.
  * Разгружены **боковая панель** (4 главных раздела + компактный футер), **верхняя панель** (только Поиск, Островок, Моя волна, ⚙) и **шапка экрана текста Stage** (убраны дублирующиеся кнопки Волны).

---

## 3. Хоткеи и управление (актуально для `v8.2.25`)

| Клавиша / жест | Действие |
| :--- | :--- |
| `Space` | Старт / Пауза |
| `→` / `←` | Перемотка вперёд / назад на 5 сек |
| `Shift + →` / `Shift + ←` | Следующий / предыдущий трек |
| `M` (`Ь`) | Вкл / выкл звук (Mute) |
| `L` (`Д`) | Открыть / свернуть `Stage` (обложка + live-текст) |
| `E` (`У`) | Открыть 10-полосный эквалайзер (`EQ`) |
| `D` (`В`) | Дизлайк текущему треку + автопропуск |
| `Esc` | Закрыть меню `⋮`, шторку, `Stage` или любую модалку |
| `Enter` в поиске / модалке | Поиск или подтверждение действия |
| ПКМ по строке трека | Открыть компактное меню `⋮` |
| Двойной клик по шапке (ПК) | Развернуть / восстановить окно |
| Свайпы (Android / моб.) | Влево/вправо по обложке — трек; вниз — свернуть экран |

---

## 4. Состав архива baseline (`18` файлов)

1. `RIFT_BASELINE.md` — этот файл (единая база состояния и патчей `v8.2.16`–`v8.2.25`)
2. `.github/workflows/build.yml` — GitHub Actions сборка Windows EXE (PyInstaller + ZIP + Release)
3. `config.py` — пути, лимиты кэша, `APP_VERSION`, атомарная запись JSON
4. `rift.py` — Flask/Waitress API (ЯМ, SC, YTM, Wave, Lyrics, Offline, Wi-Fi sync, Stats, Durations)
5. `rift_desktop.py` — десктопная обёртка PyWebView + Островок + Win32 RAM trimmer
6. `install_rift.py` — установщик окружения
7. `web/templates/player.html` — основной UI-шаблон
8. `web/templates/island.html` — шаблон мини-островка
9. `web/static/css/player.css` — стили, темы (`OLED` / `Тёмная` / кастомная), пресеты (`Качество` / `Производительность`)
10. `web/static/js/player.js` — вся клиентская логика, EQ Web Audio, караоке-синхронизация, меню `⋮`, хоткеи
11. `web/static/js/island.js` — клиент мини-островка
12. `android/app/build.gradle.kts` — Gradle + Chaquopy Python 3.12 (`versionCode = 845`)
13. `android/app/src/main/python/android_entry.py` — запуск локального сервера Rift внутри Android
14. `android/app/src/main/java/com/rift/music/MainActivity.kt` — WebView + JS Bridge + media keys
15. `android/app/src/main/java/com/rift/music/RiftPlaybackService.kt` — Foreground Service + MediaSession (Galaxy Buds 3 / AVRCP)
16. `android/app/src/main/res/drawable/ic_heart_outline.xml`
17. `android/app/src/main/res/drawable/ic_heart_filled.xml`
18. `android/app/src/main/res/drawable/ic_heart_off.xml`

---

## 5. Чеклист при выпуске следующего патча (`v8.2.26+`)

1. Работать **только от текущего кода `v8.2.25`** (не откатывать и не накладывать старые архивы).
2. Поднять версию синхронно в 5 файлах:
   * `config.py` (`APP_VERSION`)
   * `web/templates/player.html` (`.brand-tag`)
   * `android/app/build.gradle.kts` (`versionCode` +1, `versionName`)
   * `android/app/src/main/java/com/rift/music/MainActivity.kt` (`RiftAndroid/...`)
   * `android/app/src/main/java/com/rift/music/RiftPlaybackService.kt` (`RiftAndroid/...`)
3. Дописать изменения в раздел 2 файла `RIFT_BASELINE.md`.
4. Проверить синтаксис Python (`ast.parse`), баланс скобок CSS и валидацию JS.
5. Запушить и собрать релиз:
   ```powershell
   git add .; git commit -m "Rift v8.2.25: stream resume, 128/192/320k quality, watchdog & clean menus"; git push origin main; git tag -f v8.2.25; git push -f origin v8.2.25
   ```
