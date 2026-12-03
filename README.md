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

- **Opdatér:** kør én-linjen ovenfor igen (eller pak en ny ZIP ud oven i mappen og kør `INSTALLER.cmd`).
  Databasen bevares; den sikkerhedskopieres automatisk før den opdateres.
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

Websites er kun online, mens Event Universe kører, og PC'en er tændt. Control Center gøres aldrig offentligt.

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

## Data og backup

Alt, der er dit, ligger i mappen `var\` (database, backups, logfiler, medier). Den kommer aldrig med på GitHub.
Backup: `python -m event_universe backup create` (se [docs/SETUP.md](docs/SETUP.md)).

## Dokumentation

Teknisk opsætning, indstillinger og fejlfinding: [docs/SETUP.md](docs/SETUP.md). Indstillinger er miljøvariabler,
se [.env.example](.env.example).
