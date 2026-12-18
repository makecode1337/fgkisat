# Frisbeegolfkilpailut kartalla

**Sivu: [frisbeegolfkisat.fi](https://frisbeegolfkisat.fi/)**

Näyttää Suomen tulevat frisbeegolfkilpailut [Disc Golf Metrixistä](https://discgolfmetrix.com) kartalla ja
listana. Kilpailuja voi suodattaa ajankohdan, etäisyyden, ilmoittautumisen tilan ja keston mukaan, ja sarjat
ja viikkokisat näkee omilla välilehdillään. Ilmoittautuminen tehdään aina Metrixissä: jokaisessa kilpailussa on
linkki "Avaa Metrixissä".

Sivu on ei-kaupallinen, eikä sitä ylläpidä Disc Golf Metrix. Tiedot haetaan Metrixin rajapinnasta Metrixin
luvalla. Tietoja ei arvata: jos jotain ei Metrixistä saada selville, sivulla lukee "ei tiedossa".

Samasta koodista on kaksi versiota:

| | Julkinen sivu | Paikallinen versio |
|---|---|---|
| Missä ajetaan | GitHub Pages, ei omaa palvelinta | omalla koneella (`127.0.0.1`) |
| Datan haku | ajastettu GitHub Actions -työnkulku | taustasäie sovelluksessa |
| Integration code | GitHub Actionsin salaisuus | tiedostossa `.env` |
| Laskenta | selaimessa (`static/core.js`) | palvelimella (`app/filters.py`) |
| Etäisyys | linnuntie | ajomatka (OSRM), varalla linnuntie |
| Oma sijainti | vain selaimen `localStorage`ssa | tiedostossa `data/settings.json` |

## Rakenne

| Polku | Rooli |
|---|---|
| `app/metrix/api.py` | Ainoa kohta, joka tuntee Metrixin rajapinnan: kutsu, vastauksen jäsennys, ei-julkisten pudotus |
| `app/metrix/sync.py` | Haku kantaan: tallennus, päättyneiden poisto, sarjojen ja kierrosten piilotus |
| `app/metrix/locate.py` | Kilpailupaikan sijainti ratarekisteristä tai Nominatimista |
| `app/export.py` | Kokoaa julkisen sivun kansioon `site/` |
| `app/main.py`, `app/api/` | Paikallisen version palvelin (FastAPI) |
| `static/` | Käyttöliittymä: yksi HTML-sivu, vanilla JS, ei build-vaihetta |
| `static/core.js` | Suodatus, sarjat ja linnuntie selaimessa (portti Python-koodista) |
| `static/venues.js` | Kartan merkit: alle 100 metrin päässä toisistaan olevien ratojen kilpailut samaan merkkiin |
| `static/date-presets.js` | Aikaväli-valikon valmiit aikavälit, niiden nimet ja valikossa näkyvä valinta |
| `static/panel-nav.js` | Infoikkunan tasot kapealla näytöllä: radan valinta, kilpailulista ja kilpailu |
| `static/store.js` | Vastaa selaimessa samoihin `/api/…`-kutsuihin kuin palvelin |
| `static/vendor/leaflet/` | Karttakirjasto Leaflet 1.9.4 muuttamattomana (npm-paketin `dist/`) |
| `.github/workflows/publish.yml` | Ajastettu haku ja julkaisu GitHub Pagesiin |
| `tests/` | Testit. Kilpailut ovat keksittyjä tai anonymisoituja, mutta osa radoista on oikeita: neljän radan tiedot on otettu Metrixin julkisesta ratarekisteristä |

## Integration code

Metrixin rajapinta vaatii henkilökohtaisen Integration coden. Sen saa Metrixistä: kirjaudu sisään ja avaa
tilin asetukset, kohta Integration code.

- **Paikallisesti** koodi on tiedostossa `.env` (rivi `METRIX_INTEGRATION_CODE=`), joka on `.gitignore`ssa.
- **Julkaisussa** koodi on GitHubin salaisuus `METRIX_INTEGRATION_CODE` (ks. alla).
- Älä laita koodia repoon, sivun koodiin, viestiin tai komentoriville.

Ohjelma lähettää koodin vain itse rajapintakutsussa. Kutsua ei tallenneta välimuistiin, eikä koodia kirjata
lokiin, tietokantaan tai julkaistavaan dataan; virheilmoituksista se poistetaan. Testit tarkistavat tämän, ja
julkaisutyönkulku etsii koodia kansioista `site/` ja `data/` ennen kuin mitään tallennetaan tai julkaistaan.

## Julkinen sivu

### Koonti ja kokeilu omalla koneella

Tarvitset [`uv`](https://docs.astral.sh/uv/):n ja Integration coden tiedostossa `.env`. Python-paketit
asentuvat projektin omaan `.venv`-kansioon.

```sh
uv sync
uv run python -m app.export             # yksi haku Metrixin rajapinnasta + sivun koonti kansioon site/
uv run python -m app.export --no-sync   # koonti paikallisesta kannasta ilman hakua
python -m http.server -d site --bind 127.0.0.1 8080   # kokeilu: http://localhost:8080
```

- `site/data/competitions.json` sisältää vain raakadatan. Ilmoittautumisen tila, etäisyydet ja suodatus
  lasketaan selaimessa, koska ne riippuvat kellonajasta ja katsojasta.
- `generated_at` on viimeisimmän onnistuneen haun aika, ei koonnin ajohetki. Jos data on yli vuorokauden
  vanhaa, sivu kertoo siitä.
- Jos haku epäonnistuu, vanhaa datatiedostoa ei korvata ja komento palaa virhekoodilla 1.
- `site/` on `.gitignore`ssa, ja sen saa poistaa milloin tahansa.
- `static/config.js` valitsee palvelinversion; koonti kirjoittaa `site/config.js`-tiedostoon staattisen tilan.

### Julkaisu GitHub Pagesiin

Työnkulku `.github/workflows/publish.yml` käynnistyy kerran tunnissa: se ajaa testit, hakee datan ja julkaisee
sivun. Metrixiin lähtee pyyntö vain, jos edellisestä on kulunut vähintään kolme tuntia; muuten sivu kootaan
tallennetusta datasta. Näin data päivittyy 3–4 tunnin välein, vaikka GitHub viivästää ajastettuja ajoja.
Jos haku, testi tai tarkistus epäonnistuu, mitään ei julkaista ja aiempi sivu jää näkyviin.

Repon asetukset ennen ensimmäistä ajoa:

1. **Settings → Secrets and variables → Actions → Secrets:** salaisuus `METRIX_INTEGRATION_CODE`, arvona
   Integration code. Ilman sitä työnkulku pysähtyy.
2. **Settings → Secrets and variables → Actions → Variables:** muuttuja `HTTP_USER_AGENT`, jossa on sivun
   osoite ja yhteystieto (esim. `fgkisat/1.0 (+https://<tunnus>.github.io/fgkisat/;
   https://github.com/<tunnus>/fgkisat/issues)`). Se kertoo Metrixille ja Nominatimille, kuka pyyntöjä tekee.
   Ilman sitä työnkulku pysähtyy. Muuttujat eivät ole salaisuuksia, ja arvo voi näkyä julkisissa lokeissa:
   käytä vain yhteystietoa, jonka saa julkaista.
3. **Settings → Pages → Source:** "GitHub Actions".
4. Aja työnkulku ensimmäisen kerran käsin: Actions → Publish site → Run workflow, haaraksi `main` ja
   valinta **first_run** päälle. Ilman tallennettua hakutilaa työnkulku ei muuten hae Metrixistä, koska se
   ei tiedä, milloin edellinen pyyntö lähti. Ajastetut ajot jatkavat siitä.

Huomioita:

- **Älä koskaan lisää työnkulkuun `pull_request`- tai `pull_request_target`-käynnistintä.** Työnkulku käsittelee
  salaisuutta, eikä pull requestin koodia saa ajaa siinä.
- Koodi annetaan vain niille askelille, jotka sitä tarvitsevat. GitHub peittää salaisuudet lokeista.
- Kansio `data/` (kanta, ratarekisteri ja Nominatim-vastaukset) säilytetään ajojen välillä GitHubin
  välimuistissa. Siinä ei ole koodia eikä ei-julkisia kilpailuja; tämä on tärkeää, koska julkisen repon
  välimuistin voivat lukea muutkin työnkulut.
- Kanta kertoo, milloin Metrixiin lähti edellinen pyyntö. Jos välimuistia ei saada palautettua (esimerkiksi
  GitHub on poistanut sen), ajot pysähtyvät virheeseen "No fetch state" eivätkä hae mitään, ja aiempi sivu
  jää näkyviin. Aja silloin työnkulku käsin first_run-valinnalla, kun viimeisimmästä ajosta, joka ei
  pysähtynyt tähän virheeseen, on kulunut yli 3 tuntia (Actions-välilehti).
- Työnkulku ajetaan vain `main`-haaralla. Välimuisti on haarakohtainen, joten muulla haaralla tehty haku
  ei näkyisi `main`-haaran ajoille, ja Metrixiin voisi lähteä pyyntöjä alle 3 tunnin välein.
- Jäljelle jäävä aukko: jos haku onnistuu mutta välimuistin tallennus epäonnistuu (tai koodin
  vuototarkistus estää sen), seuraava ajo ei tiedä tästä pyynnöstä ja voi hakea jo tunnin päästä.
- Kun kannan rakenne muuttuu (`SCHEMA_VERSION` kohdassa `app/db.py`), kilpailudata haetaan uudelleen,
  mutta edellisen pyynnön aika säilyy. Siihen asti, kun uusi haku on sallittu (enintään 3 tuntia), ajot
  päättyvät virheeseen, koska julkaistavaa dataa ei ole, ja aiempi sivu jää näkyviin.
- GitHub poistaa ajastetut ajot käytöstä julkisessa repossa, jos repossa ei ole 60 päivään toimintaa.
  Ne saa takaisin päälle Actions-välilehdeltä.
- Työnkulku asentaa vain haun tarvitsemat paketit (`uv sync --no-group server`), ei FastAPIa eikä uvicornia.
- Actionit on kiinnitetty commit-tunnisteisiin. Päivittäessä vaihda tunniste ja sen vieressä oleva versiokommentti.

### Tietosuoja ja tietoturva

- Sivulla ei ole palvelinta, tietokantaa, kirjautumista, evästeitä eikä kävijäseurantaa.
- Oma sijainti tallentuu vain selaimen `localStorage`en. Etäisyydet lasketaan selaimessa. Aiempien versioiden
  tallentama profiili (rating, syntymävuosi, sukupuoli) poistetaan selaimesta automaattisesti.
- Selain ottaa yhteyttä vain kolmeen paikkaan: sivun omaan osoitteeseen (GitHub Pages, joka näkee kävijän
  IP-osoitteen), OpenStreetMapin laattapalvelimeen (karttakuvat) ja Nominatimiin (osoitehaku, vain kun
  käyttäjä painaa Hae). Selain ei ota yhteyttä Metrixiin.
- `index.html`:n Content-Security-Policy sallii skriptit vain sivun omasta osoitteesta ja yhteydet vain edellä
  mainittuihin palveluihin. Jos lisäät uuden ulkoisen palvelun, lisää se myös sinne.
- Rajapinta palauttaa myös kilpailuja, jotka eivät ole Metrixissä julkisia (`Visibility: link-only`). Ne
  pudotetaan heti jäsennyksessä: niitä ei tallenneta, kirjata lokiin eikä julkaista.
- Kaikki Metrixistä ja Nominatimista tuleva teksti ajetaan `esc()`-funktion läpi ennen sivulle kirjoittamista
  (`static/app.js`). Pidä tästä kiinni uutta HTML:ää lisätessä.
- Metrixin kommenttikenttä ("Lisätiedot") näkyy vain paikallisessa versiossa. Järjestäjät kirjoittavat siihen
  joskus nimensä ja puhelinnumeronsa, joten `app/export.py` jättää sen pois julkisesta datatiedostosta.
  Työnkulku ei tallenna kommentteja edes tietokantaan (`STORE_COMMENTS=false`), koska kanta säilytetään
  Actions-välimuistissa, jonka julkisen repon muut työnkulut voivat lukea.

Verkkotunnusta käyttöön otettaessa: vahvista tunnus GitHubin tilin asetuksissa (Pages → Verified domains),
laita Pages-asetuksista päälle "Enforce HTTPS" ja ota kaksivaiheinen tunnistus käyttöön sekä GitHubissa että
verkkotunnuksen myyjällä.

## Paikallinen versio

Paikallisessa versiossa on lisäksi ajomatkat ja reittiviiva sekä vaihdettava alkuperäinen ulkoasu.

### Asennus ja käynnistys

```sh
uv sync
cp .env.example .env   # lisää Integration code, ks. alla
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Avaa <http://127.0.0.1:8765>. Ensimmäisellä käynnistyksellä data haetaan taustalla: yksi pyyntö Metrixin
rajapintaan ja ratarekisteriin, minkä jälkeen uusien kilpailupaikkojen sijainnit haetaan Nominatimista (yksi
haku sekunnissa; tyhjällä välimuistilla muutama minuutti, sen jälkeen sekunteja). Sen jälkeen data päivittyy `SYNC_INTERVAL_HOURS` välein,
kun sovellus on käynnissä. "Päivitä"-painike hakee uudelleen aikaisintaan tunnin kuluttua edellisestä hausta.
Myös epäonnistunut haku lasketaan: virheen jälkeen uutta pyyntöä ei lähetetä ennen kuin väli on kulunut.

**Jos sama Integration code on myös julkaistun sivun käytössä**, aseta paikallisen version `.env`-tiedostoon
`AUTO_SYNC=false`. Muuten sekä GitHubin työnkulku että paikallinen versio hakevat kumpikin muutaman tunnin
välein, ja Metrix saa kaksinkertaisen määrän pyyntöjä. Päivitä-painike toimii asetuksesta riippumatta.

Vanhemmasta versiosta päivitettäessä tietokannan kilpailut ja hakuhistoria tyhjennetään ja haetaan uudelleen;
ajomatkojen välimuisti säilyy. Vanhan profiilin tiedot poistuvat tiedostosta `data/settings.json`, kun oma
sijainti seuraavan kerran asetetaan tai poistetaan.

Palvelin kuuntelee vain omaa konetta (`127.0.0.1`). Se hyväksyy vain osoitteet `127.0.0.1` ja `localhost`,
jotta toinen verkkosivu ei voi lukea kotisijaintia DNS rebinding -tempulla, eikä se tee muutoksia, joita
toisen sivuston sivu lähettää selaimesi kautta (Origin-otsake). Toiseksi sivustoksi lasketaan myös saman
koneen toinen palvelin (eri portti).

### .env

| Muuttuja | Pakollinen | Kuvaus |
|---|---|---|
| `METRIX_INTEGRATION_CODE` | kyllä | Henkilökohtainen koodi Metrixin tilin asetuksista. Ks. [Integration code](#integration-code). Ilman sitä automaattinen päivitys ei käynnisty (lokissa varoitus). |
| `HTTP_USER_AGENT` | suositeltava | User-Agent Metrixille ja Nominatimille. Nominatim edellyttää sovellusta yksilöivää arvoa. |
| `SYNC_INTERVAL_HOURS` | ei | Automaattisen päivityksen väli tunteina (oletus ja vähimmäisarvo 3). |
| `WINDOW_MONTHS` | ei | Kuinka monta kuukautta eteenpäin kisat haetaan (oletus 6, enintään 11). |
| `DRIVING_ENABLED` | ei | `false` poistaa ajomatkat käytöstä, jolloin omaa sijaintia ei lähetetä reitityspalveluun (oletus `true`). |
| `OSRM_BASE_URL` | ei | Reitityspalvelimen osoite (oletus julkinen `https://router.project-osrm.org`). |

`.env` on `.gitignore`ssa, eikä salaisuuksia kirjata lokeihin.

### Ajomatka ja reitti

Kun oma sijainti on asetettu, etäisyydet ovat ajomatkoja (km ja arvioitu ajoaika), ja lista, sarjat sekä
enimmäisetäisyyden suodatin käyttävät niitä. Radan avaaminen piirtää reitin omasta sijainnista radalle.

- Reititys tulee julkisesta OSRM-palvelusta. **Oman sijainnin koordinaatit lähetetään sinne** noin 11 metrin
  tarkkuuteen pyöristettyinä. Lokeihin koordinaatteja ei kirjata.
- Ajomatkat haetaan yhdellä pyynnöllä ja tallennetaan tietokantaan 60 päiväksi. Reittiviiva haetaan vasta kisaa
  avattaessa ja tallennetaan välimuistiin 30 päiväksi.
- Jos palvelu ei vastaa tai reittiä ei ole, näytetään linnuntie-etäisyys ja siitä kerrotaan listan yläpuolella.
  Linnuntietä lyhyempi ajomatka hylätään virheellisenä.

### Taustapalvelu ja työpöytäkuvake (Linux, valinnainen)

`contrib/discgolf-dashboard.service` on systemd --user -yksikkö, joka ajaa palvelimen matalalla prioriteetilla.
Se olettaa projektin olevan kansiossa `~/projects/fgkisat`; muuta rivi `WorkingDirectory`, jos
se on muualla.

```sh
mkdir -p ~/.config/systemd/user
cp contrib/discgolf-dashboard.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user start discgolf-dashboard      # käynnistä nyt
systemctl --user stop discgolf-dashboard       # pysäytä
```

Työpöytäkuvake käynnistää palvelun tarvittaessa ja avaa sovelluksen selaimessa. Kuvakkeen oikean klikkauksen
valikossa on "Pysäytä taustapalvelu". Aja projektikansiossa:

```sh
sed "s|@PROJECT_DIR@|$PWD|g" contrib/discgolf-dashboard.desktop > "$(xdg-user-dir DESKTOP)/Frisbeegolfkisat.desktop"
chmod 755 "$(xdg-user-dir DESKTOP)/Frisbeegolfkisat.desktop"
```

### Poistaminen kokonaan

```sh
systemctl --user disable --now discgolf-dashboard 2>/dev/null
rm -f ~/.config/systemd/user/discgolf-dashboard.service
rm -f "$(xdg-user-dir DESKTOP)/Frisbeegolfkisat.desktop"
systemctl --user daemon-reload
```

Poista sen jälkeen projektikansio (koodi, `.venv`, `.env`, tietokanta, välimuisti, oma sijainti). Sovellus ei
asenna mitään muuta projektikansion ulkopuolelle kuin uv:n yhteisen pakettivälimuistin (`uv cache clean`).

## Ominaisuudet

### Suodattimet

Vasemman paneelin jokaisen osion voi avata tai sulkea, ja tila muistetaan selaimessa. Suljetun osion otsikossa
näkyy piste, jos sen suodatin on käytössä. Ajankohta-osion Aikaväli-valikossa on valmiit aikavälit lähimmästä
viikonlopusta alkaen, nimettyinä päivämäärien ja kuukausien mukaan (esimerkiksi 9.12. katsottuna "Viikonloppu 12.–13.12.",
"Viikonloppu 19.–20.12.", "Seuraavat 7 päivää", "Joulukuu", "Tammikuu", "Tammikuun viikonloput", "Seuraavat 3
kuukautta" ja "Kaikki"). Nimet päivittyvät päivän vaihtuessa, vaikka sivu olisi auki, mutta jo valitut päivät
pysyvät ennallaan. Oletus on "Kaikki". Jos päivät valitaan itse, valikossa lukee "Oma aikaväli". Kun kahdella
valinnalla on samat päivät, valikko pitää sen, jonka valitsit. Osiossa on myös rajaus "Vain viikonloput", joka rajaa
valitun aikavälin viikonloppuihin. Päivärajaus koskee kisan alkamispäivää. Viikonloppurajaus näyttää kisat, joiden jokin päivä osuu lauantaille tai sunnuntaille.
Arkipyhiä ei huomioida.

Muut suodattimet: enimmäisetäisyys (kun oma sijainti on asetettu), ilmoittautumisen tila (auki tai suljettu)
ja kesto päivinä. Kisat, joiden tietoa suodatin tarvitsee mutta jota ei ole, jäävät pois, ja niiden määrä
kerrotaan listan yläpuolella.

### Kartan merkit ja radan infoikkuna

- **Kori = rata.** Korin ketjuissa oleva luku on radan kilpailujen määrä, ja korin väri on radan parhaan
  ilmoittautumistilan väri (auki > ei vielä auki > sulkeutunut > ei ilmoittautumisaikaa tai ei tiedossa).
- **Ryhmittely.** Kun kartta on zoomattu kauas, ruudulla alle 48 pikselin päässä toisistaan olevat radat
  yhdistetään yhdeksi merkiksi (kaksi koria päällekkäin), jonka luku on kilpailujen yhteismäärä. Hiiren vieminen
  merkin päälle listaa radat, ja klikkaus lähentää ryhmään. Zoomitasosta 13 alkaen jokaisella radalla on oma
  merkkinsä.
- **Lähekkäiset radat.** Alle 100 metrin päässä toisistaan olevat radat, kuten saman puiston eri layoutit, ovat
  aina samassa merkissä, koska erilliset merkit olisivat päällekkäin lähes suurimpaan zoomiin asti. Merkki on
  sen radan kohdalla, jolla on eniten kilpailuja, ja se on nimetty saman radan mukaan. Metrixin tarkka sijainti
  menee kuitenkin likimääräisen edelle. Merkin vihjeteksti kertoo ratojen määrän, infoikkunan otsikko
  luettelee radat kukin omalla värillään, ja listassa jokaisen kilpailun rata näkyy samalla värillä. Jos Metrix
  ei nimeä kilpailun rataa, sen kohdalla lukee "Rata ei tiedossa", eikä sitä lasketa omaksi radakseen.
- **Radan nimi** näkyy korin alla zoomitasosta 11 alkaen.
- **Likimääräinen sijainti** (katkoviiva) tarkoittaa, että sijainti on päätelty radan nimestä eikä Metrixin
  ratatunnisteesta.
- **Infoikkuna.** Radan klikkaus avaa puolen ikkunan levyisen infoikkunan: vasemmalla radan kilpailut, oikealla
  valitun kilpailun tiedot (ajankohta, ilmoittautuminen, ilmoittautuneet, rata, PDGA-taso, linkki Metrixiin ja
  paikallisessa versiossa myös järjestäjän lisätiedot). Kartta ei liiku, vaan ikkuna avautuu sille puolelle, jolla klikattu merkki ei ole. Listasta
  avattaessa ikkuna avautuu vasemmalle ja kartta siirtyy niin, että rata näkyy ikkunan vieressä. Ikkuna
  sulkeutuu ✕-painikkeesta, Esc-näppäimellä tai klikkaamalla karttaa.
- **Infoikkuna puhelimessa.** Kun ikkuna on enintään 1000 px leveä, infoikkuna peittää koko ruudun ja
  näyttää yhden tason kerrallaan.
  - Ensin valitaan rata. Ensimmäisenä on "Kaikki kilpailut", sitten radat, joista kustakin näkyy
    kilpailujen määrä ja seuraavan kilpailun päivä.
  - Sitten näkyvät radan kilpailut ja lopuksi valittu kilpailu.
  - Jos paikalla on yksi rata, ikkuna alkaa kilpailulistasta. Jos kilpailuja on vain yksi, se alkaa
    suoraan kilpailusta. Myös rata, jolla on yksi kilpailu, avautuu suoraan kilpailuun.
  - Kilpailulistasta tai `?open=`-linkistä avattu kilpailu näkyy heti. Vasemman yläkulman nuoli
    (‹ Kilpailut, ‹ Radat) vie radan listaan ja sieltä radan valintaan.
  - Jokainen taso on oma merkintänsä selaimen historiassa, mutta osoite ei muutu. Puhelimen oma
    takaisin-ele palaa siksi tason kerrallaan, ja ylimmällä tasolla se sulkee ikkunan. Vasta sen
    jälkeen se poistuu sivulta.
  - ✕ ja Esc sulkevat ikkunan heti. Sivun uudelleenlataus avaa ikkunan samalle tasolle.

### Haku, välilehdet ja osoiteparametrit

**Viikkokisat-välilehti** näyttää suodatetuista kilpailuista ne, joiden nimessä on viikkokisa, viikkokilpailu,
viikkarit, vk-kisat tai weekly. Muuta ei päätellä, koska rajapinta ei kerro kilpailun tyyppiä: esimerkiksi
viikoittain pelattava talviliiga ei näy välilehdellä, ellei nimessä sano niin.

Oikean paneelin hakukenttä rajaa Kilpailut-, Sarjat- ja Viikkokisat-listoja nimen, radan ja sarjan mukaan.
Haku koskee vain listoja, ei karttaa. Sivun voi avata parametreilla `?q=<hakusana>`,
`?open=<kisan Metrix-id>` ja `?tab=series` tai `?tab=weekly`.

### Ulkoasu

Julkisella sivulla on yksi ulkoasu (`static/theme.css`, rajattu valitsimella `html[data-theme="disc"]`).
Paikallisessa versiossa vasemman paneelin linkki "Perinteinen ulkoasu" / "Uusi ulkoasu" vaihtaa sen ja
alkuperäisen ulkoasun välillä.

## Testit

```sh
uv run pytest
```

Noden testit ajetaan yhden pytest-testin kautta. Testit eivät koskaan ota yhteyttä verkkoon eivätkä lue
oikeaa `.env`-tiedostoa. Tärkeimmät suojaavat:

- **Salaisuus ja ei-julkiset kilpailut:** haku keksityllä rajapintavastauksella päästä päähän. Testikoodia,
  ei-julkisten kilpailujen tunnisteita ja nimeä ei saa löytyä kannasta, välimuistista, viennistä, sivukansiosta
  eikä lokista, ei myöskään epäonnistuneen haun jälkeen.
- **Rajapinnan jäsennys:** kentät, aikavyöhykkeet, puuttuvat arvot, virhevastaukset ja muodon muutokset.
- **Suojat:** tyhjä, virheellinen tai selvästi vajaa vastaus ei korvaa vanhaa dataa.
- **Sarjat ja kierrokset**, päättyneiden kilpailujen poisto ja vanhan tietokannan päivitys.
- **Python ↔ JS:** selaimessa ajettava logiikka (`static/core.js`) on portti Python-koodista
  (`app/filters.py`), ja niitä pitää muuttaa yhdessä. Vertailutesti `tests/test_js_parity.py` ajaa
  Python-toteutuksen joukolle syötteitä (`tests/parity_vectors.py`) ja vaatii `core.js`:ltä identtiset tulokset.
- **Sivu ja skripti:** jokainen elementti, jota `app.js` hakee, on sivulla, skriptit jäsentyvät, eikä sivun
  koodissa ole rajapintakutsuja.
- **Testiaineisto:** ei puhelinnumeroita, sähköposteja eikä ei-julkisia kilpailuja.

Node-testit tarvitsevat Noden (ei npm-paketteja) ja paikallisen version testit FastAPIn; ne ohitetaan, jos
niitä ei ole asennettu.

Vertailutestin tilannekuvan (`tests/fixtures/parity_db.json`) voi päivittää kannasta komennolla
`uv run python -m tests.parity_vectors --snapshot data/app.db`. Tilannekuva anonymisoidaan automaattisesti:
nimet, radat, osoitteet ja tunnisteet korvataan keksityillä, koordinaatteja siirretään hieman ja kommentit
korvataan. Päivämäärät, ilmoittautumisajat ja sarjarakenne säilyvät, koska testit tarvitsevat niitä.
`tests/test_fixtures_privacy.py` tarkistaa, ettei aineistoon jää oikeita nimiä. Aja testit ennen commitointia.

## Mistä data tulee

| Tieto | Lähde |
|---|---|
| Kilpailut: nimi, päivät, kellonaika, rata, lisätiedot (vain paikallinen versio), ilmoittautumisaika, ilmoittautuneet, PDGA-taso, sarjarakenne | Metrixin rajapinta `api.php?content=competitions` (Integration code), yksi pyyntö haun aikana |
| Radan koordinaatit | Metrixin ratarekisteri `api.php?content=courses_list`, enintään kerran vuorokaudessa (myös epäonnistunut yritys lasketaan) |
| Sijainti, kun rataa ei löydy rekisteristä tunnisteella eikä nimellä | Nominatim (OpenStreetMap), kun paikan nimellä on täsmälleen yksi paikkatyyppinen osuma |
| Ajomatka, ajoaika ja reitti (vain paikallinen versio) | OSRM, `table`- ja `route`-rajapinnat |

Metrix antoi luvan 1.12.2026 näillä ehdoilla, ja sivu noudattaa niitä:

- Rajapintaa saa käyttää; Metrixin julkisia sivuja ei lueta skripteillä.
- Yksi kutsu muutaman tunnin välein. Automaattinen haku tehdään enintään kolmen tunnin välein ja käsin
  enintään kerran tunnissa. Raja tarkistetaan haun yhteydessä (`run_sync`) tietokantaan tallennetusta
  edellisestä pyynnöstä, epäonnistuneet mukaan lukien. Siksi työnkulun ajaminen käsin tai uudelleen, tai
  `app.export`in toistuva ajo, ei lisää pyyntöjä: liian pian ajettu haku kokoaa sivun tallennetusta datasta.
- Integration code pysyy palvelimella (GitHubin salaisuutena tai tiedostossa `.env`) eikä päädy sivun koodiin.
- Sivu on ei-kaupallinen, mainitsee Metrixin ja ohjaa ilmoittautumaan Metrixiin.

Kilpailutiedot © Disc Golf Metrix ja kilpailujen järjestäjät. Kartta ja osoitehaku © OpenStreetMapin tekijät.
Leaflet on BSD 2-Clause -lisensoitu (`static/vendor/leaflet/LICENSE`).

Tämän projektin oma koodi on MIT-lisenssin alainen (`LICENSE`). Lisenssi ei koske Metrixin kilpailudataa,
OpenStreetMapin karttoja eikä Leafletia; niihin pätevät lähteiden omat ehdot. Palaute ja virheilmoitukset:
https://github.com/makecode1337/fgkisat/issues

## Tunnetut rajoitteet

- **Rajapinta vaihtuu.** Metrix uudistaa rajapintansa kaudelle 2027, ja nykyiset kutsut korvataan jossain
  vaiheessa. Muutos kohdistuu tiedostoon `app/metrix/api.py`. Jos vastauksen muoto muuttuu, haku epäonnistuu
  tarkoituksella, vanha data jää näkyviin ja sivu varoittaa vanhentuneista tiedoista vuorokauden jälkeen.
- **Puuttuvat tiedot.** Rajapinnasta ei saa luokkia eikä luokkaehtoja, enimmäispelaajamäärää, SFL-tietoa,
  paikkakuntaa eikä kilpailun tyyppiä. Siksi sivulla ei ole luokkasuodatinta, luokkiin pääsyn arviointia,
  täynnä-tietoa eikä SFL-merkintöjä; ne näkyvät Metrixissä.
- **Ilmoittautumisaika.** Jos kilpailulle ei ole Metrixissä ilmoittautumisaikaa, tila on "Ei
  ilmoittautumisaikaa": rajapinnasta ei näe, onko ilmoittautuminen auki ilman aikarajoja vai ei käytössä
  lainkaan. Jos Metrix antaa alkamis- tai päättymispäivän ilman kellonaikaa (tai ilman aikavyöhykettä),
  aikaa ei arvata: raja näytetään pelkkänä päivänä, ja sinä päivänä tila on "Ei tiedossa". Ennen sitä ja
  sen jälkeen tila tiedetään. Kumpikin jää pois, jos ilmoittautumissuodatin on päällä (määrä kerrotaan
  listassa). Ilmoittautuneiden määrä näytetään, jos se on yli nolla tai kilpailulla on ilmoittautumisaika.
- **Sarjat.** Jos pääkilpailu ja sen alla olevat kilpailut jakautuvat yli 7 päivän ajalle, kyse on sarjasta:
  pääkilpailu piilotetaan ja osakilpailut näytetään. Muuten kyse on yhden tapahtuman kierroksista tai lohkoista:
  kierrokset piilotetaan ja tapahtuma näytetään. Koska tyyppiä ei saada, viikkokisasarja, jonka koko kesto on
  enintään 7 päivää, tulkitaan yhdeksi tapahtumaksi.
- **Sarjan pääkilpailu puuttuu**, jos sarja alkoi yli viikko sitten: rajapinta antaa vain haun aikavälillä
  alkaneet. Osakilpailut näkyvät silloin sellaisinaan, ja sarja tunnistetaan nimen alusta (osa ennen ensimmäistä
  nuolta). Sarjat-välilehdellä tällaisella sarjalla ei ole linkkiä Metrixiin.
- **Sijainti.** Kun kilpailu on Metrixissä linkitetty rataan, jolla on koordinaatit, sijainti on tarkka. Muille
  sijainti haetaan ratarekisteristä nimen perusteella tai Nominatimista, ja vain yksiselitteinen tulos
  hyväksytään; nämä on merkitty likimääräisiksi. Loput näkyvät vain listassa merkinnällä 📍?. Kisan nimestä ei
  poimita paikkakuntaa. Jos Nominatim ei vastaa, sijaintihaut lopetetaan siltä haulta ensimmäiseen virheeseen,
  ja paikat haetaan seuraavalla kerralla. Jos Metrixin ratarekisteriä ei saada (eikä aiempaa kopiota ole),
  sijainteja ei haeta lainkaan ennen kuin se saadaan: ilman sitä haulta puuttuisivat radan tarkat
  koordinaatit ja paikkakunta, ja tulos jäisi voimaan. Virhesivuja tai muuten käyttökelvottomia vastauksia
  ei tallenneta välimuistiin.
- **Vajaa vastaus.** Jos rajapinta palauttaa alle puolet kannassa jo olevista saman aikavälin kilpailuista (ja
  niitä on vähintään 20), haku hylätään ja vanha data säilyy. Jos lasku on todellinen, poista `data/app.db`.
- **Treenit ja kokoukset.** Metrix listaa myös treeni- ja hallivuoroja sekä seurojen kokouksia kilpailuina.
  Ne näkyvät listassa muiden kisojen tapaan.
- **Virheelliset koordinaatit.** Jos radan koordinaatit ovat Metrixissä Suomen ulkopuolella, kisa näytetään
  varoituksen kanssa. Sen etäisyys on silloin todennäköisesti väärä.
- **Karttalaatat** tulevat OpenStreetMapin julkiselta palvelimelta, jolla ei ole toimintatakuuta ja jonka
  [käyttöehdot](https://operations.osmfoundation.org/policies/tiles/) rajoittavat raskasta käyttöä. Jos sivun
  kävijämäärä kasvaa, laatat pitää vaihtaa maksulliseen tai omaan palveluun.
