# pizerow · Stacja domowa 4.0

Raspberry Pi Zero W, Raspberry Pi OS Trixie, Python 3.11+, SQLite 3.38+, I²C-1.

Rejestrator `main.py` zapisuje co 10 s w UTC. Interfejs wyświetla czas Warszawy
i odświeża dane co 30 s. Nie wymaga CDN ani Node.js na Raspberry.

## Przepływ danych

Czujniki → `main.py` → SQLite (`temperature.db`) → FastAPI (`api.py`) → przeglądarka (`index.html`)

1. **Odczyt i zapis.** Co 10 s `main.py` odczytuje czujniki przez magistralę I²C
   i zapisuje dostępne pomiary w SQLite ze znacznikiem czasu w UTC.
2. **API.** Na żądanie przeglądarki `api.py` odczytuje dane z SQLite. Dla historii
   grupuje pomiary według zakończonych minut i zwraca w JSON średnią, minimum,
   maksimum i liczbę próbek z każdej minuty. Bieżące odczyty udostępnia osobno.
3. **Wykres.** JavaScript w `index.html` pobiera historię przez HTTP i odświeża
   dane co 30 s, gdy strona jest widoczna. Dla dłuższych zakresów wygładza
   średnie minutowe i rysuje wykres na elemencie `<canvas>` z osią czasu
   w strefie `Europe/Warsaw`.

## Aktualizacja działającej wersji


Zatrzymaj ręczny test BH1750. Jako admin z katalogu źródeł wykonaj:

    bash upgrade.sh

Skrypt zakłada dwie aktywne usługi systemd temperature i temperature-api
na porcie 8000, ze skryptami w ~/temperature i bazą temperature.db.
Wymaga sudo do systemctl. Zatrzymuje obie usługi, zapisuje kopię kodu i bazy
do ~/temperature-backup-XXXXXXXX, sprawdza sześć odczytów, aktualizuje kod,
dodaje kanał 6 i uruchamia usługi. Pozostałe trasy starego API pochodzą z
lokalnego legacy_v3.py. Test końcowy oczekuje świeżego odczytu światła.
W razie błędu podczas wdrożenia skrypt próbuje przywrócić kod i usługi.
Baza zachowuje dodany kanał oraz wszystkie nowe pomiary. Migracja jest addytywna.
Przy ręcznym powrocie do v3 zatrzymaj usługi, skopiuj z kopii api.py, main.py
i index.html do ~/temperature i uruchom obie usługi. Nie nadpisuj działającej bazy.

    systemctl status temperature temperature-api --no-pager
    curl -fsS http://localhost:8000/station/summary
    journalctl -u temperature -u temperature-api -n 40 --no-pager

## Nowa instalacja bez danych

Włącz I²C, zapewnij użytkownikowi dostęp do /dev/i2c-1. Zainstaluj zależności:

    sudo apt install python3-smbus python3-fastapi python3-uvicorn
    python3 schema.py
    python3 main.py --probe
    python3 -u main.py

W drugim terminalu z tego samego katalogu:

    python3 -m uvicorn api:app --host 0.0.0.0 --port 8000 --workers 1

Otwórz http://pizerow.local:8000/ lub adres IP Raspberry. API jest przeznaczone
do zaufanej sieci lokalnej. Skrypt upgrade.sh służy wyłącznie do aktualizacji v3.

## Dane i wykresy

| Kanał | Czujnik | Pomiar | Adres I²C |
| --- | --- | --- | --- |
| 1 | LM75A | Temperatura | `0x48` |
| 2 | AHT20 | Temperatura | `0x38` |
| 3 | AHT20 | Wilgotność względna (RH) | `0x38` |
| 4 | BMP280 | Temperatura | `0x77` |
| 5 | BMP280 | Ciśnienie | `0x77` |
| 6 | BH1750 | Oświetlenie | `0x23` |

| Temat | Szczegóły |
| --- | --- |
| Pomiar oświetlenia | BH1750 pracuje w trybie `0x20`. Po 200 ms odczytuje się wartość surową. Wynik w luksach to `RAW / 1,2`. Brak odczytu światła przy pracy ciągłej nie zatrzymuje innych pomiarów. |
| `GET /station/summary` | Zwraca `rows` w kolejności kanałów, punkt rosy (`dew`) w °C, wilgotność bezwzględną (`absolute`) w g/m³ oraz trend ciśnienia (`slope`) w hPa/h. Punkt rosy obliczany jest wzorem Magnusa dla wody ze stałymi 17,62 i 243,12. Brakujące wyniki mają wartość `null`. |
| Trend ciśnienia | Regresja liniowa średnich minutowych z ostatnich 6 h. Wymaga co najmniej 324 minut z danymi i co najmniej 354 min między pierwszą a ostatnią minutą z danymi. |
| `GET /station/latest` | Zwraca listę sześciu elementów, po jednym na kanał. |
| `GET /station/history` | Obsługuje `channel=2..6`, `hours=1..168` i opcjonalne `since` w minutach Unix. |
| `GET /dashboard-minutes` | Zwraca historię kanału 1. |
| `/docs` | Dokumentacja API. |

Wykresy korzystają z zamkniętych minut. Dla 1/6/12 h pokazują średnie
minutowe, dla 24/48 h centrowane 5 minut, dla 168 h centrowane 30 minut
(29 pełnych wag i dwie połówki). Okno maleje symetrycznie przy lukach
i końcach zakresu. Statystyki uwzględniają liczebność surowych próbek.
Ostatnie punkty mogą zmienić się po nadejściu kolejnych minut.

## Testy poza Raspberry

    python3 -m pip install fastapi httpx
    python3 -m unittest -v
    node test_window.js

Repozytorium powinno zawierać tylko źródła.
