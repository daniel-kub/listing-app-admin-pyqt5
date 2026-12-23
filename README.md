# Listing App – panel administracyjny (PyQt5)

Aplikacja desktopowa do zarządzania użytkownikami, ogłoszeniami, zgłoszeniami, kategoriami i filtrami. Odpowiednik panelu SwiftUI (`listing-app-admin-swiftui`), korzysta z tego samego API (`/api/admin/...`). Sprawdzana na macOS. Kod przewiduje też Windows i Linuksa, ale tam nie była uruchamiana.

## Uruchomienie

Wymaga Pythona 3.11 lub nowszego.

```sh
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m listing_admin
```

## Adres serwera: `BACKEND_URL`

Kolejność:

1. zmienna środowiskowa przy starcie: `BACKEND_URL=https://ogloszenia.example.com .venv/bin/python -m listing_admin`, a dla zbudowanej aplikacji `open --env BACKEND_URL=… "dist/Listing Admin.app"`,
2. adres wbudowany podczas budowania,
3. `http://localhost:8000`.

Poza siecią lokalną wymagany jest HTTPS. Weryfikacji certyfikatu nie da się wyłączyć.

## Testy

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/pytest
```

Używają sztucznego serwera w pamięci. Nie potrzebują backendu, sieci ani pęku kluczy.

## Budowanie

```sh
BACKEND_URL=https://ogloszenia.example.com .venv/bin/python scripts/build_app.py
```

PyInstaller buduje tylko dla systemu, na którym działa. Wynik jest w `dist/` (na macOS `Listing Admin.app`).

### Podpis i notaryzacja (macOS)

```sh
BACKEND_URL=https://ogloszenia.example.com \
CODESIGN_IDENTITY="Developer ID Application: Nazwa (TEAMID)" \
.venv/bin/python scripts/build_app.py

ditto -c -k --keepParent "dist/Listing Admin.app" dist/ListingAdmin.zip
xcrun notarytool submit dist/ListingAdmin.zip --keychain-profile PROFIL --wait
xcrun stapler staple "dist/Listing Admin.app"
```

Bez `CODESIGN_IDENTITY` podpis jest lokalny (ad hoc): na innych Macach aplikację zablokuje Gatekeeper, a po przebudowaniu macOS może zapytać o dostęp do pęku kluczy.

## Budowa

- `src/listing_admin/core` – sieć, sesja, walidacja i logika ekranów. Bez PyQt5, pilnuje tego test.
- `src/listing_admin/ui` – okna, komponenty i ekrany.
- `tests` – testy rdzenia i interfejsu (pytest-qt).

Najważniejsze zasady:

- **Jedna pętla:** Qt i asyncio działają razem dzięki `qasync`. Nie ma `exec_()`: okna dialogowe otwiera `open()`, a menu `popup()`.
- **Zadania widoku:** `Lifetime` przerywa wczytywanie po zamknięciu widoku. Zmiany (decyzja, ban, zapis, usunięcie) zawsze kończą się same.
- **Sesja:** w aplikacji trwa najwyżej jedno odświeżenie tokenu, a kilka kopii programu synchronizuje blokada pliku. Tokeny są tylko w pamięci i w systemowym magazynie haseł. Gdy magazynu nie ma, sesja znika po zamknięciu aplikacji.
- **Nawigacja:** filtry, wyszukiwanie i strona listy są częścią `Route`, więc działa historia, a okno po restarcie wraca w to samo miejsce.
- **Decyzje o ogłoszeniach:** `updated_at` jest odsyłane jako nietknięty tekst z serwera. Szczegóły ogłoszenia nie odświeżają się same.
- **Kategorie i filtry:** `force=true` jest wysyłane dopiero po potwierdzeniu ostrzeżenia o utracie danych.
- **Tekst z serwera nigdy nie jest HTML-em.** Zdjęcia pobiera osobny klient, bez tokenu.

## Skróty

W systemach innych niż macOS zamiast ⌘ jest Ctrl.

| Skrót | Działanie |
|---|---|
| ⌘1–⌘6 | sekcje w kolejności z paska bocznego |
| ⌘[ / ⌘] | wstecz / dalej |
| ⌘R | odśwież |
| ⌘F | szukaj na liście |
| ⇧⌘N | dodaj użytkownika |
| ⌘N / ⌘W | nowe okno / zamknij okno |
| ⌘+ / ⌘- , ← / → | powiększenie i zmiana zdjęcia w podglądzie |

## Do wiadomości

- **Licencja:** PyQt5 jest dostępne na GPL v3 albo na licencji komercyjnej Riverbank. Rozpowszechnianie aplikacji poza GPL wymaga licencji komercyjnej.
- **`device_type`:** przy logowaniu aplikacja wysyła `macos`, `windows` albo `linux`. Kontrakt API nie określa wartości dla innych systemów niż macOS. Backend zapisuje je tylko jako etykietę sesji.
- **PyQt5 jest przypięte do 5.15.11 / Qt 5.15.18.** Nowsza para źle czyta wbudowany `qt.conf` na macOS 27.
