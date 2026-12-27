# Bzyk83 Picon Updater (Enigma2)

Pobiera pikony dla kanałów z bukietów i utrzymuje je aktualne. Napisany od nowa, na wzór wtyczki Chocholousek Picons.

## Instalacja

OpenATV, OpenPLi, VTi i podobne:

    wget -O /tmp/picon.ipk https://raw.githubusercontent.com/bzyk83/Bzyk83-Picon-Updater/main/paczki/enigma2-plugin-extensions-bzyk83piconupdater_1.4.1_all.ipk
    opkg install /tmp/picon.ipk

DreamOS: plik `.deb` z katalogu `paczki`, polecenie `dpkg -i`.

Potem restart GUI. Wtyczka jest w menu wtyczek jako „Bzyk83 Picon Updater”.

Następne wersje zainstalujesz z menu wtyczki: sama sprawdza GitHub przy otwarciu i pyta o zgodę. Można też nacisnąć OK na pozycji „Wersja wtyczki”.

## Pikony

Katalog [`picony`](picony) to domyślne źródło wtyczki. Każdy zestaw jest osobnym plikiem ZIP w `picony/sets`.

| Autor | Rozmiary | Warianty |
|---|---|---|
| zet71 | 50x30, 100x60, 220x94, 220x132, 330x198, 400x170, 400x240 | 32bit, 8bit (nazwy i referencje) |

Loga nadawców (Canal+, Polsat Box, Player i inne) są w osobnych zestawach `zet71-nadawcy-*`, w tych samych rozmiarach i wariantach.

Pikony są dziełem podanych autorów, a logotypy należą do ich właścicieli.

## Inne źródła

* plik ZIP lub katalog w tunerze (np. na USB); pliki z „picon” lub „pikon” w nazwie wtyczka znajdzie sama w `/tmp`, `/home/root` i `/media/*`,
* adres pliku ZIP (`https://…/zbior.zip`),
* adres repozytorium zrobionego przez `tools/make_repo.py`.

Archiwa 7z i RAR trzeba najpierw przepakować do ZIP.

## Układ zbioru

    Autor/220x132/*.png
    Autor/220x132/czarne/*.png      wariant
    Autor/100x60/19.2E/*.png        katalogi satelitów są łączone
    Autor/Nadawcy/220x132/*.png     loga nadawców

Rozmiar może być też częścią nazwy (`picon-220x132`). Gdy go brak, wtyczka czyta go z pierwszej pikony w katalogu.
Pliki nazywają się kodem kanału (`1_0_1_3ABD_514_13E_820000_0_0_0.png`) albo nazwą (`tvp1hd.png`).

## Jak dobierana jest pikona

Ustawienie „Dopasowanie pikon”:

* **po referencjach, potem po nazwie** (domyślnie),
* **po nazwie, potem po referencjach**,
* **tylko po referencjach**: pliki nazwane kodem kanału, także dla innego typu usługi (SD/HD/UHD),
* **tylko po nazwie**: pliki nazwane jak kanał, np. `tvp1hd.png`.

Gdy włączone są oba sposoby, kanał IPTV może też dostać pikonę kanału satelitarnego o tej samej nazwie.
Jeśli włączone jest uzupełnianie braków, wtyczka szuka potem tak samo u innych autorów w tym samym rozmiarze.

Pikona jest zapisywana w tunerze pod kodem kanału, niezależnie od sposobu dopasowania (przy kopiowaniu całego zestawu pod swoją nazwą).
Strumienie bez kodu kanału są zapisywane pod nazwą.

Usuwane są tylko pikony, które zapisała ta wtyczka i których nikt później nie podmienił.
Pikona o tej samej nazwie co nowa jest zastępowana, także gdy pochodzi z innego źródła.

## Loga nadawców

Po włączeniu ustawienia „Loga nadawców” wtyczka zapisuje loga w katalogu, z którego czyta je skin, domyślnie `piconProv`
(w skinie HD Glass17 w katalogu danych skina). Pokaże je tylko skin, który ma miejsce na logo nadawcy.
Jeśli obok jest katalog `piconProv_220x132`, loga trafiają także do niego.

W HD Glass17 logo widać na rozszerzonym infobarze, gdy „Drugi typ Pikon” (menu skina, EXTRA INFOBAR) to „only Prov” albo „Sat and Prov”,
oraz na liście kanałów, ale tylko w niektórych typach: „G17(+several event)” 2–4, „G17 events” 3–6, „Poster” i „Big Icons”.

Plik nazywa się jak nadawca na liście kanałów, wielkimi literami (`CANAL+.png`, `CYFROWY POLSAT.png`).
Nazwy nadawców pochodzą z `lamedb`, a dla IPTV z plików `/etc/iptvprov.list` i `/etc/my_iptvprov.list` skina HD Glass17 (wiersze `fragment adresu,Nazwa`).
Każde logo jest też zapisane pod własną nazwą (`PILOTWP.png`).

## Własne repozytorium

    python3 tools/make_repo.py ZBIOR WYNIK --name "Nazwa"

Powstaje `index.json` i `sets/*.zip`; katalog WYNIK można wgrać na dowolny serwer WWW.
Serwer obsługujący zakresy (HTTP Range) pozwala pobierać tylko potrzebne pikony zamiast całego archiwum.

## Pliki

* `/etc/enigma2/piconupdater.json`: lista pikon zapisanych przez wtyczkę
* `/tmp/piconupdater.log`: dziennik ostatniej aktualizacji
* `/tmp/piconupdater_missing.txt`: kanały bez pikony

## Budowanie i testy

Nowe wydanie: numer w `src/plugin.py` (`VERSION`), opis w `ZMIANY.md`, potem `sh build.sh`, który tworzy paczki i `paczki/version.json`.

    sh build.sh
    python3 tests/test_engine.py
