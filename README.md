# Rift для Windows и Android

В версии 8.2.27 beta 5 вставьте ссылку на открытый плейлист Spotify в поиск Rift.exe или Rift VPN. Вход не требуется. Проверьте найденные треки и нажмите **Добавить в Rift**. В длинных плейлистах Spotify может показать только часть списка. На Android также обновлены поиск текста, выбор версии и автотакт.

[Windows x64 · RAR](https://github.com/t54654632-creator/Rift/releases/download/rust-8.2.27-beta.5/Rift-Rust-Windows-x64.rar) · [Android ARM64 · APK](https://github.com/t54654632-creator/Rift/releases/download/rust-8.2.27-beta.5/Rift-VPN-android-arm64.apk) · [Контрольные суммы](https://github.com/t54654632-creator/Rift/releases/download/rust-8.2.27-beta.5/SHA256SUMS.txt)

[Классическая версия 8.2.25 · предыдущий патч с входом](https://github.com/t54654632-creator/Rift/releases/download/rust-8.2.26-beta.4/Rift-Classic-Spotify-patch.rar) · [Инструкция для Spotify](Rift-Rust/README.md)

Для экономии оперативной памяти распакуйте весь архив и запустите **Rift-Lite.exe**. Он работает через Windows MediaPlayer и собственное окно на Rust без процессов WebView2. Введите запрос с клавиатуры и нажмите Enter. В **Rift.exe** доступен полный интерфейс с эквалайзером, плейлистами, текстами и нативным мини-плеером. Оба режима используют одну новую медиатеку. Закройте один режим перед запуском другого.

**Rift VPN** устанавливается на Android отдельно от основного приложения. VPN подключается средствами телефона. Сборка улучшает восстановление потока при обрывах. Доступ к музыке зависит от сети и требований сервиса к входу.

Исходники и инструкции для сборки находятся в [Rift-Rust](Rift-Rust/README.md) и [Rift-Android](Rift-Android/README.md). В корне обновлён веб-интерфейс классической версии 8.2.25. Для этой беты используйте отдельные каталоги ниже, так как старые сценарии сборки в корне собирают предыдущую версию.


# Rift v8.0

Модульный локальный десктопный музыкальный плеер для Windows: **Яндекс Музыка (320 кбит/с)**, **SoundCloud без токена** и **YouTube Music** в одном минималистичном OLED/Dark-интерфейсе.

## Архитектура (v8.0)

```text
Rift/
├── config.py            # Пути (APP_DIR / DATA_DIR / _MEIPASS), атомарная запись конфигов, HTTP_SESSION с ретраями
├── logger.py            # Ротируемый логгер (logs/rift.log, 3×3 МБ) с уровнями DEBUG/INFO/WARNING/ERROR
├── db.py                # SQLite (WAL + busy_timeout=5000 + wal_checkpoint(TRUNCATE)), TTL-кэш и дисковый аудиокэш
├── discord_rpc.py       # Нативный Discord IPC Rich Presence (Listening) без сторонних библиотек
├── providers/
│   ├── yandex.py        # Яндекс Музыка (OAuth, 320k, Моя волна, чарты, LRC)
│   ├── soundcloud.py    # SoundCloud без токена (__sc_hydration + track_authorization + yt-dlp fallback)
│   └── youtube.py       # YouTube Music + yt-dlp маршрутизатор потоков
├── web/
│   ├── templates/       # player.html, island.html
│   └── static/          # css/player.css, css/island.css, js/player.js, js/island.js
├── rift.py              # Flask API-сервер, Taste Engine, Lyrics, HLS/Range-стриминг
├── rift_desktop.py      # Win32 / pywebview оболочка + Островок + graceful_shutdown() с watchdog
└── install_rift.py      # Установщик Rift.exe в %LOCALAPPDATA%\Rift с переносом базы и созданием ярлыков
```

## Быстрый старт

* **Из исходников:** запусти `Rift_Desktop.bat` (или `.venv\Scripts\python.exe rift_desktop.py`).
* **Как приложение Windows:** запусти `Install_Rift_App.bat` — скрипт соберёт `Rift.exe`, перенесёт `rift_library.db`, `ym_token.txt`, `discord_rpc.json` в `%LOCALAPPDATA%\Rift` и создаст ярлыки на Рабочем столе и в «Пуске».
* **Автосборка на GitHub:** при пуше тега `v8.0` workflow `.github/workflows/build.yml` соберёт `Rift-Windows-v8.0.zip` в раздел **Releases**.

## Лицензия

[MIT](LICENSE)
