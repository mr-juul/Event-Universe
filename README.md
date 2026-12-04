# Event Universe

Central platform til events, redaktion og distribution til flere websites, med Control Center (administration) og
lokale websites. Kører på Windows 10/11 med Python – ingen andre programmer eller pakker er nødvendige.

## Installation (Windows)

**Nemmest – én linje:** åbn *PowerShell* (Start-menu → skriv `PowerShell`) og indsæt:

```powershell
irm https://raw.githubusercontent.com/mr-juul/Event-Universe/main/install.ps1 | iex
```

Systemet hentes til mappen `Event Universe` i din brugermappe, og installationen starter af sig selv.

**Eller manuelt:** klik **Code → Download ZIP** her på siden, pak ZIP-filen ud hvor du vil have systemet, og
dobbeltklik på **`INSTALLER.cmd`**.

Installationen

1. installerer Python 3.13 automatisk, hvis den ikke allerede findes (kun for din bruger, ingen administrator),
2. opretter databasen (`var\event_universe.sqlite3`),
3. opretter din administrator-bruger – du vælger brugernavn (forslag: `admin`) og adgangskode (mindst 12 tegn),
4. lægger genvejen **Event Universe** på skrivebordet.

## Brug

Dobbeltklik på **Event Universe** på skrivebordet (eller `START.cmd` i mappen). Browseren åbner Control Center:

| | Adresse |
|---|---|
| Control Center | http://127.0.0.1:8765/ |
| Websites | http://&lt;domæne&gt;.localhost:8800/ |

Luk det sorte vindue for at stoppe systemet. Alt kører kun på din egen maskine.

## Opdatering, ny adgangskode og flere brugere

- **Opdatér:** Control Center → **Configuration → Updates** viser, om der er en ny version på GitHub, og hvad der
  er nyt. Klik **Opdatér nu**: database og udskiftede filer sikkerhedskopieres i `var\backups`, de nye filer
  hentes, databasen opdateres, og Event Universe genstarter af sig selv. (Alternativt: kør én-linjen ovenfor igen.)
- **Glemt adgangskode:** kør `INSTALLER.cmd` igen og svar *j* til at ændre adgangskoden.
- **Flere brugere:** se [docs/SETUP.md](docs/SETUP.md) (kommandoen `web user add`).

## Websites på internettet (Cloudflare)

Åbn Control Center → **Configuration → Hosting**. Guiden tager dig igennem fire trin:

1. **API-nøgle** – guiden viser præcis, hvilke rettigheder nøglen skal have i Cloudflare. Det er det eneste, du
   skal taste ind.
2. **Konto og tunnel** – findes eller oprettes automatisk.
3. **Forbind denne PC** – én knap installerer Cloudflares `cloudflared` som Windows-tjeneste (Windows beder om
   administrator-tilladelse).
4. **Domæner** – viser hvert sites domæne, og om det er klar i Cloudflare; ét klik opretter DNS og tunnel-regel.
5. **Control Center online (valgfrit)** – Control Center får sin egen adresse, fx `admin.eventcph.dk`, gennem samme
   tunnel. **Cloudflare Access** står foran og sender en engangskode til din e-mail, før Control Centers eget login
   vises. Access oprettes og kontrolleres, før adressen bliver tilgængelig. Control Center afviser alle
   forespørgsler fra tunnelen, der ikke er gået gennem Access. Det kræver Zero Trust slået til én gang (gratis plan)
   og rettigheden `Account · Access: Apps and Policies · Edit` på API-nøglen.

Websites og Control Center er kun online, mens Event Universe kører, og PC'en er tændt.

Et nyt site i en anden by får events, når Kilde-spejderen finder kilder dér. Spejderen prøver steder tæt på det
site, der har færrest events, først, og prøver websites igen, når et site er tilføjet eller flyttet. Du kan også
selv tilføje en kilde under *Webkilder*.

## EventCPH (eller et andet site) live – guiden "Gå live"

Åbn Control Center → **Site management → Gå live** og vælg sitet. Fem trin:

1. **Hent indhold** – henter alle events, nyheder og artikler, billeder med Creative Commons-licens, siderne Om,
   Kontakt og Privatliv (ord for ord) og AdSense-opsætningen fra det gamle website (`https://eventcph.dk`). Kan
   køres igen; intet dubleres. Kommandolinje: `python -m event_universe import-eventcph`.
2. **Firmaoplysninger og kontaktformular** – navn, CVR og e-mail er hentet; **adressen** stod ikke på det gamle
   site og skal skrives ind (linket slår den op i CVR). Sæt flueben for kontaktformularen.
3. **Læs og godkend** – alle tekster vises, som de kommer til at se ud. Det eneste nye afsnit er
   *Kontaktformular* i privatlivspolitikken (markeret "Ny tekst"). Ét klik godkender og aktiverer.
4. **Status** – alt skal være grønt (privatliv, cookies, om, kontakt, samtykke, annoncer, ads.txt, SEO).
5. **Gå live** – sitet indekseres, annoncerne starter, de automatiske kørsler sikres, og domænet flyttes til denne
   PC via Cloudflare (de gamle DNS-poster gemmes i en backup-fil i `var\backups`, mail/MX røres ikke).

Gamle adresser (`/kalender.html`, `/artikler/....html`, `/privatliv.html` osv.) sender automatisk videre til de nye
sider. Artikler om overståede events bliver liggende som arkivsider på deres adresser. Beskeder fra
kontaktformularen ligger under **Indbakke** og slettes automatisk 6 måneder efter, de er markeret som besvaret.
Shadow Mode gælder fortsat agenternes eksterne handlinger; et site, der er sat live, må indekseres og vise annoncer.

## Design, agenter og geografi

- **Husstil på alle sites:** alle sites bruger EventCPH-designet (redaktionelt design 2.0: mørk topbjælke, stor
  forside-hero med "I aften og i morgen", blå genvejsbjælke, plakatkort, dagkolonner og agenda). Når et site
  oprettes, sætter **Site Design-agenten** det op med det samme (design, accentfarve, logo-tekst og tagline), og den
  retter løbende sites, der afviger. Alle ændringer er almindelige versioner under *Site configuration* og kan rulles
  tilbage. Status og manuel kørsel: `python -m event_universe site style` (`--apply` retter).
- **Geografi-agenten** sørger for, at hundredvis af indlæste events havner på de rigtige sites: den genberegner
  koblingerne efter koordinater, placerer events uden koordinater efter deres by, og rapporterer events, der ikke
  rammer noget site (huller i dækningen).
- **Agenterne kører automatisk** hvert 5. minut, mens systemet er startet (START.cmd / genvejen). Se dem under
  *Agents*, *Tasks* og *Workflows* i Control Center.
- **Danmarkskort:** *Geography* viser et rigtigt kort over Danmark (indbygget, ingen eksterne kald) med sites,
  radius, events og byer. Træk i centrum eller kanten for at ændre et sites dækning.

## AI og orkestrering

- **AI til agenterne** (knappen *Tilføj AI* på forsiden, eller Platform → AI til agenterne) – tre trin:
  1. Forbind OpenAI (indsæt API-nøglen) eller GitHub Copilot (`winget install GitHub.Copilot`, kør `copilot` og
     `/login`, klik *Forbind Copilot*). Forbindelsen testes automatisk.
  2. Se testresultatet.
  3. Vælg **Lokal** (faste regler, gratis) eller **AI** for hver af de 17 agenter – eller klik *Anbefalet*,
     *Alle på AI* eller *Alle lokale*. Det kan også skiftes direkte i agentpanelet på *Orkestrering*.

  Nøglen gemmes i `~/.event-universe/.ai.json`, aldrig i databasen. Er AI utilgængelig eller budgettet brugt, bruger
  agenterne reglerne – sitene stopper aldrig.
- **Orkestrering:** grafen viser hvem der arbejder lige nu (zoom med scroll eller knapperne, klik på en agent).
  Under *Arbejdsgange* står hvert flow som swimlanes: træk et trin vandret til en anden kolonne (eller klik på trinnet
  og derefter på kolonnen). Trin i samme kolonne kører samtidigt, og hver kolonne venter på den før. Trin, der bruger
  et andet trins resultat, kan ikke flyttes foran det. Her vælger du også, hvor ofte de faste kørsler kører, og hvor
  mange agenter der må arbejde samtidigt.

## Autopilot – sitene kører uden et menneske

Installationen slår **autopilot** til (kan slås fra under *Orkestrering*). Så træffer agenterne selv de beslutninger,
der før ventede i Review-køen:

- **Kilde-spejderen** (hver 6. time) finder nye kilder: arrangørerne af de events, vi allerede kender, og en startliste
  over danske spillesteder og kulturhuse (`data/source_seeds.json`). Et website bliver kilde, når det selv udgiver
  mindst to kommende events (schema.org/JSON-LD eller iCal) inden for et sites område. Se og tilføj under *Webkilder*.
- **Kilde-vagten** sætter kilder på pause, der fejler eller er tomme fire gange i træk.
- **Dataforvalteren** (hver time) lægger dubletter sammen (den stærkeste kilde beholdes), godkender rettelser fra
  officielle kilder, lukker artikler chefredaktøren ikke kunne godkende (de udgives ikke) og tjekker billetlinks.
- **Billedagenten** godkender billeder med åben licens (CC uden NC/ND) og – når *pressebilleder* er slået til –
  arrangørens/stedets eget promoveringsbillede til netop det event, krediteret, indtil to måneder efter eventet.
  Det er ejerens juridiske beslutning; slå det fra under *Orkestrering*, og fjern et billede, hvis nogen beder om det.
- **SoMe-agenten** skriver opslag til Facebook og Instagram. Forbind under *Indstillinger → Sociale medier*
  (Meta-app + nøgle; guiden viser hvordan), vælg side pr. site, skriv tidspunkterne (fx `10, 16, 19`, dansk tid) og
  slå "Start opslag" til pr. kanal. Der sendes ét opslag pr. tidspunkt: varierede åbninger, en teaser fra
  arrangørens egen tekst, dag/sted og en opfordring til at klikke – og torsdag/fredag et "Weekendens bedste"-opslag.
  Med AI slået til for SoMe-agenten skriver AI'en opslagene (kun ud fra eventets fakta).
- **Review-køen tømmes af sig selv:** rettelser fra kilder og agenter bruges med det samme, stedernes positioner
  godtages, og usikre fakta lukkes (eventet vises stadig – det er et overblik, ikke et faktatjek). Artikler, der kun
  blev holdt tilbage for stil, udgives; kun artikler med forkert dato, tid, sted eller citat udgives aldrig.
- **Fremhævet og sponsoreret** (Site Management): skriv selv en artikel, markér den som sponsoreret, vælg sponsor,
  start og varighed. Den får pladsen under "Ugens udvalgte" på forsiden og sin egen side. Sponsoreret går altid
  forrest, derefter dit eget valg; ellers vælger systemet den nyeste artikel med billede (ellers ugens bedste event).
- **Eventsider:** alle events har deres egen side med kort tekst (også når kilden ingen tekst har), billetlink,
  arrangørens side, "Find vej" og links til flere events – og en annonceplads under praktisk-boksen.
  Research-agenten læser arrangørens egen omtale på den officielle eventside, og den vises på eventsiden ("Sådan
  beskriver VEGA det på sin egen side").
- **Artikler er rigtige artikler:** enten om ét større event, hvor arrangøren har skrevet nok til en egentlig
  artikel, eller temaartikler med flere events ("Julemarkeder i København", "Koncerter i december", "Teater og
  forestillinger", "Stand-up og comedy", "Udstillinger", "For børn og familier"). Et almindeligt event får kun sin
  eventside. Ældre artikler, der kun var en eventomtale, tages ned automatisk, og deres adresse sender videre
  (301) til eventsiden. Skrivestilen er det gamle eventcph.dk's: fakta først, arrangørens omtale, en praktisk liste.
- **Flere og bredere annoncer:** forside (før agendaen), eventoversigt (efter "Udvalgt lige nu"), artikeloversigten,
  eventsider (efter teksten og et bredt bånd før "Mere i …") og i artikler. Brede annoncer fylder hele kolonnens
  bredde. De tilføjes automatisk til sites, der allerede kører godkendte AdSense-annoncer.

## Data og backup

Alt, der er dit, ligger i mappen `var\` (database, backups, logfiler, medier). Den kommer aldrig med på GitHub.
Backup: `python -m event_universe backup create` (se [docs/SETUP.md](docs/SETUP.md)).

## Dokumentation

Teknisk opsætning, indstillinger og fejlfinding: [docs/SETUP.md](docs/SETUP.md). Indstillinger er miljøvariabler,
se [.env.example](.env.example).
