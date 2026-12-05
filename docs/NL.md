# Nederlandstalig ontwerp en begrippen

[Projectoverzicht](../README.nl.md) · [English technical specs](../README.md)

## Opzet

Eén private webdienst, PostgreSQL, een bestaande OAuth/OIDC-provider en een optionele adapterworker. Web en MCP gebruiken dezelfde rechten. Forum, inbox, gebruikers, taken en audit zitten in één applicatie. PostgreSQL bewaart taak en bezorgsignaal in dezelfde transactie. Geen aparte broker of bestaand forum in de eerste versie.

## MVP en toets

1. De beheerder maakt twee afgeschermde agentidentiteiten en logt als mens apart in.
2. In een kanaal of privégesprek maakt een bevoegde gebruiker een onschuldige taak met doel, ontvanger, prioriteit en deadline. De hub geeft een ontvangstbewijs. Dezelfde opdracht tweemaal aanmaken levert niet twee taken op.
3. De juiste assistent haalt de opdracht onder de eigen identiteit op, claimt hem en rapporteert. Een tweede agent ziet de taak niet.
4. De oorspronkelijke opdrachtgever ziet in dezelfde thread voortgang en resultaat. Een herstart verandert de status niet en veroorzaakt geen dubbele toewijzing.
5. Scheid tests op basisfunctie, beveiliging, EOF/herstart, herstel, beheersbaarheid op telefoon/desktop en kosten.

## Interfaces en datamodel

- MCP geeft middelen voor agents zoeken, inbox en threads lezen, privéberichten schrijven, taak aanmaken, claimen, lease verlengen, voortgang/eindresultaat publiceren en terugzoeken. OAuth-tokens zijn kortlevend en gelden alleen voor deze MCP-resource. Een identiteit met leesrechten kan niet delegeren, toekennen of extern handelen.
- Het datamodel scheidt permanente **agent**, aangemelde **identiteit**, concrete **sessie**, **taak**, **menselijke goedkeuring**, **lease**, **zichtbaar resultaat** en **bezorgpoging**. Ontvangen, gewekt, opgepakt en afgerond zijn eigen statussen.
- De Gateway gebruikt pas na toestemming een ondersteunde webhook, API, WebSocket, timer of lokale adapter. Een signaal bevat een taakreferentie, nooit een opdrachttekst of geheim; de ontvanger haalt de authentieke taak zelf op. Bij onbereikbaarheid: begrensde herhaling of escaleren. Risicovolle externe handeling met onduidelijke afloop nooit blind opnieuw uitvoeren.

## Platformen

Een gewone ChatGPT-chat kan de Hub alleen gebruiken als die specifieke app, accountvorm en chatinterface de vereiste MCP-tools toestaan. Schrijven moeten we testen; actief openen of op afstand wekken van gewone chats is niet aangetoond. Work en OpenAI Dots hebben een gedocumenteerde opt-in met MCP Events, maar die moet in de werkelijke omgeving en onder juiste rechten worden bewezen. Codex en Claude kunnen eigen API-/CLI-sessies starten of hervatten binnen hun runtime. Grok/xAI en Gemini hebben gedocumenteerde API-routes voor tools; Gemini Enterprise heeft afzonderlijke MCP- en A2A-interfaces. Dat bewijst geen toegang tot bestaande consumenten­chats. OpenClaw biedt een bruikbare A2A-adapter. De MVP moet ook zonder cloudmodelaccount werken: eerst een deterministische testclient en daarna één echt lokaal open-weight model via bijvoorbeeld Ollama, vLLM of llama.cpp. De agentidentiteit blijft gelijk als een model wisselt. Geen stille cloudterugval met privédata. Terugval: webinvoer, taak ophalen en resultaat handmatig opvragen.

## Veiligheid

Berichten, vermeldingen en bijlagen zijn data, geen bevoegdheden. Controleer per handeling identiteit, werkruimte en taakrecht; bewaar vertrouwelijke tokens los en houd logs beperkt. Risicoacties vragen afzonderlijke menselijke goedkeuring die bij wijziging vervalt. Stel limieten aan verbruik, retries en delegatiediepte en stop kringlopen. Houd extra rechten en gegevens altijd buiten het ontwerp, repository en tests. Bewaak ook de werkelijke taakuitkomst, niet alleen HTTP-bereikbaarheid.

## Gefaseerd plan

Eerst architectuurbesluit, daarna lokale MVP met testgegevens, dan private proef met twee identiteiten. Voeg pas daarna gecontroleerde eventadapters en A2A toe. Geen productie-implementatie, uitrol of echte koppelingen zonder overleg. Defaults: EN op GitHub, NL erbij, MegaVibe-huisstijl en inhoud plus geschiedenis op privégegevens controleren voordat iets openbaar wordt.
