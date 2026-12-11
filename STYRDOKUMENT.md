# STYRDOKUMENT – Fast_Render

Version: 2026-12-11. Målplattform: **Bforartists 3.5.1 / Blender 3.5.1 API**, render-motor **BLENDER_EEVEE**.

## 1. Projektmål
Open-source-tillägget Forest Turbo ska göra skogsscener med tusentals instanser snabbare vid **animationens slutrendering och interaktiv 3D View**. Optimera verkliga flaskhalsar i bildrutetid, minne och scene-dependency-updates. Varken viewport-FPS eller lågt samplesvärde i sig är bevis på effektivare animation. Ändringar får inte tyst förstöra bildrutor.

## 2. Versionslåsning och backward compatibility
- Primär miljö: Bforartists 3.5.1. Använd endast 3.5-API; `NodeTree.inputs.new`, `Scene.eevee`, `scene.render.engine='BLENDER_EEVEE'`. Inget EEVEE Next/4.x API utan versionshanterat separat stöd.
- Registrering och avregistrering måste fungera utan läckande handlers.
- Blender 3.5.x får användas för lokala automatiserade API-tester, men får **inte** utges för att vara ett Bforartists 3.5.1-test.

## 3. En enda PR (hård regel)
- Endast repo: `Northsw-spec/Fast_Render`.
- Endast **PR #1**: `feature/animation-safe-eevee-forest` -> `main`.
- Ingen andra PR, inget direktarbete i main, ingen merge, rebase/force-push, stängning eller auto-merge utan uttryckligt användarbeslut.
- Om en PR inte kan uppdateras: dokumentera konkret fel och avvakta ny instruktion; öppna aldrig ersättnings-PR automatiskt.
- Håll commits små och förståeliga inom samma PR; checka status och fortsätt produktivt utan passiv Actions-väntan.

## 4. Arkitekturbeslut
### 4.1 Scengenerering
- Trädens väldefinierade källor är direkta meshobjekt i en vald Collection.
- Skapa en punktmesh och en Geometry Nodes-modifierare; instanser ska återanvända källmesh.
- Plantering: deterministiskt seed; viktad sampling över terrängtrianglarnas världsarea; bounded attempts; avståndstest och lutningsgräns.
- Varje punkt har ett **beständigt träd-ID** för stabil art/rotation/skala även vid culling eller ombyggnad. ID får inte baseras på ny, komprimerad mesh-indexering.
- Förvaltade datablock märks; råkällor och material får inte muteras.

### 4.2 Animation: konservativ union-culling
- Animationsintervall = inklusive `scene.frame_start` till `scene.frame_end` eller explicita start/slut.
- Beräkna punktens visibility för **varje samplad bildruta** och behåll om den kan vara synlig på någon ruta; ta aldrig bara aktuell kameras synliga punkter.
- Räkna med faktisk kameratransform/lins per bildruta, ortografisk och perspektiv.
- Ta konservativ hänsyn till maximal trädkrona och vald överskärmsmarginal.
- Samplingssteg >1 är tillåtet som opt-in men kan missa snabba kamerarörelser; markera som risk.
- Animationsbanan kan ha rörelse under shutter/subframe som helt saknas vid integer-sampling. Safe-default: ingen temporal motion blur; dokumentera och erbjud extra marginal/sampling när detta används.
- Undvik upprepad generering per frame: **bygg en enda statisk tillåtna-punkter-mängd för klippet**.
- Återställ scenernas ursprungliga bildruta även om bearbetning misslyckas.
- Dynamisk kamera, ny kamera eller ändrad kamerabana efter optimering kräver ny optimering. Tydlig UI-varning.

### 4.2b Animation: 16 tidssegment utan Python-handler
- Partitionera den fullständiga frame-rangen i högst **16 tidssegment**. Varje trädpunkts 16-bitarsmask markerar segment där trädet är synligt under **någon** av segmentets samplade bildrutor.
- Beräkna masken vid Generera/Optimize Entire Animation och spara i punktattributet `ft_chunk_mask`.
- Kör `GeometryNodeInputSceneTime` och numerisk bitextraktion i Geometry Nodes, före `Instance on Points`, så att varje rendering visar endast kandidater för det aktuella segmentet. **Detta är en nodutvärdering per bildruta, inte GPU-beräknad culling.** Kostnaden för nodutvärdering måste jämföras mot sparat renderarbete.
- Uppdatera inte punktmesh med Python per bildruta. Om `ft_animation_step > 1` får segmentläge inte aktiveras; fall tillbaka till helklippets union och varna.
- Alla 16 maskbitar måste representeras exakt som 0–65535 för att undvika flyttalsprecisionsfel. För bildrutor utanför förberett intervall varna tydligt.
- Om en trädkrona ger felaktiga synliga artefakter vid segmentgränser, öka frustummarginal eller stäng av segmentculling. Detta är inte bevisad GPU-speedup förrän mätning finns.

### 4.3 Animation: temporalt stabil LOD
- LOD får inte blinka vid tröskeln när kameran rör sig.
- Standard: beräkna minsta kameradistans under animationsintervallet för varje träd och välj **samma LOD-nivå på samtliga bildrutor**.
- Använd punktattribut på mesh för fast low/high-val, kopplat till Named Attribute-nod i GN.
- Dynamic-distance-LOD kan endast finnas som val med tydlig flimmervarning. Vårt animationsläge använder alltid konstant klassificering.
- Transparent bladverk och överlappande trädkronor kan fortfarande dominera GPU. Dokumentera att polygon-LOD inte optimerar allt.

### 4.4 EEVEE 3.5-profiler
- Minst två profiler: `Animation Fast` (måttlig kvalitetspåverkan) och `Extreme` (t.ex. mycket låga samples och nedsatt renderupplösning).
- Varje inställning måste finnas i aktuell 3.5-API och kontrolleras med `hasattr`; inte försök sätta inaktuella 4.x-attribut.
- Spara ursprungliga värden och kunna återställa dem.
- Skuggor, AO och transparens är medvetna bildkvalitetsval; i skog kan skuggor också påverka culling utanför synfältet.
- I **EEVEE 3.5** går det inte att anta att `SceneEEVEE.use_shadows` finns. Skuggprofil styr `Light.use_shadow` och `use_contact_shadow` per använd ljusdatablock, med backup och återställning per datablocknamn. Notera att delade Light-datablock kan påverka flera scener tills profilen återställts.
- LOD-proxies måste återge varianternas materialindex och lämna source modifier-data orörd. Warn om wind/deformations-modifierare på källträd eftersom råmesh-LOD saknar sådana.

### 4.5 Faktiskt snabbare slutrendering av animation (forskningsbaserat)
- Blender 3.5 `RenderSettings.use_persistent_data` får erbjudas i en **uttryckligen vald animationsprofil**; det kan återanvända renderdata mellan bildrutor men ökar RAM/VRAM-användning. Profilen måste spara/återställa värdet. `use_high_quality_normals` får endast ändras i vald profil.
- Bladmaterial med `Material.blend_method == 'BLEND'` får konverteras till `CLIP` med användarens uttryckliga opt-in och inställbar `alpha_threshold`. Ändra aldrig `OPAQUE` eller `HASHED` automatiskt. Backa upp före varje ändring och erbjud återställning.
- Source-material är delade datablock. UI och dokumentation måste varna att konverteringen påverkar alla användare av samma material i hela Blend-projektet tills återställning.
- `Optimize Entire Animation` får **inte** automatiskt sänka resolution, samples eller ljuskvalitet. En separat inställning med standardvärde OFF krävs.
- Med skuggkastande ljuskällor aktiva ska frustumbaserad bortsortering vara avstängd som standard: träd utanför kameran kan fortfarande ge viktiga skuggor i bild. Tillåt en separat risk-override när användaren accepterar effekten.
- Med motion blur aktiv ska integer-frame-culling vara avstängd, eftersom kameran/objekt kan exponeras i subframe-tidpunkter som inte föranalyserats.
- Dokumentera forskningslänkar och säkra slutsatser i [TECHNICAL_RESEARCH.md](TECHNICAL_RESEARCH.md). Blanda inte ihop dokumenterad Blender-funktion med verifierad speedup på användarens GPU.
- Fria render-profiler och materialoperationer måste vara **reversibla över sparade .blend-filer** när namngivna datablock finns kvar.

### 4.6 3D View-optimering (nytt huvudmål 2.4)
- Varken `VIEW_3D`-optimering, preview-framträdande eller snabb navigation får sänka resolution, samples, geometri eller annan kvalitet i F12 utan separat uttryckligt val.
- Använd `GeometryNodeIsViewport` (Blender 3.5 API) för att begränsa instansantalet i viewport. Punkturvalet ska baseras på det permanenta träd-ID:t så att culling inte ger ryckig omfördelning av synliga träd.
- Om genererade LOD-proxies finns: valbar **enbart viewport** low-poly instansväg även för närliggande träd. F12 ska använda sin separata high/low LOD-klassificering.
- Densitetsreglage i 3D View ska uppdatera en märkt Geometry Nodes math-node direkt, utan att resampla 3 000–50 000 träd eller återskapa hela nodgrafen.
- Viewport Turbo ska vara uttrycklig och reversibel: `SpaceView3D.shading.type='SOLID'`, studio light, valfritt overlays OFF, cavity/skuggor OFF, samt `SceneEEVEE.taa_samples` för viewport. **Inte** `taa_render_samples`.
- Bevara viewport-profiler per screen-område med identifierare och originalinställningar; rapportera när en layoutändring gör full återställning omöjlig. Ändra inte arbetsytor automatiskt.
- Inget automatiskt aktiverat globalt `scene.render.use_simplify` för viewport, eftersom det kan påverka slutrenderingens kvalitet.
- Avgränsning: alternativ viewport-proxy kan ha annan form än källmodellen; användaren måste granska geometri och alpha i faktisk EEVEE/Rendered-läge innan leverans.
- Mät interaktiv prestanda med ett GUI-redraw-test (uppskattad redraw wall time) och renderingsprestanda separat med äkta sekvensrendering. Var transparent med att en redraw-timer inte mäter faktisk GPU-FPS.
- Diagnostik ska vara beskrivande (punkter, original/proxy-faces, masked points, BLEND-material) och aldrig misstas för GPU-mätvärden.

## 5. Säkerhet och integritet
- Modifiers, scene camera, frame, original mesh, material och användarsamlingar får inte oavsiktligt skrivas över.
- Allt genererat ska kunna byggas om utan orphan datablocks; genererade samlingar och proxyobjekt ska identifieras.
- Alla långvariga beräkningar har ändliga gränser och korrekt felmeddelande.
- På fel: originalbildruta återställs; inga halvfärdiga originalobjekt ändras.

## 6. CI och tester
Snabba tester i samma PR:
1. Syntax för samtliga Python-filer.
2. Isolerad ren Python för frustum/union/LOD/segmentmask-beslut, samt skuggtillståndens backup och återställning.
3. Blender 3.5 / Bforartists 3.5.1 smoke när binär finns: addon-install, registrering, generering, modifier-noder, 3 000 instanser, framåt- och bakåtrendering 3–10 bildrutor.
4. Kontrollera statiska source-ID och LOD-attribut över bildrutor.
5. Kontrollera återställning av EEVEE-profil och `frame_current` vid undantag.
6. Inga falska 'PASS' för saknad GPU/runtime.

## 7. Benchmarkkontrakt
- Mät samma scen före/efter med identiska upplösningar, samples och kvalitet om test av **algoritmisk** acceleration; om kvalitet ändras, märk det separat.
- Benchmarkscener: 3 000 träd, 10 000 träd, orbit-kamera, fly-through-kamera och stillbild. Inkludera transparent lövverk och tunga träd som separat testfall.
- Redovisa total render-tid, median per bildruta, p95, minne, generationstid, bildkvalitetens avvikelser och systeminfo. GPU-skalning beror på faktiskt VRAM/driver.
- Vägra skriva '2× snabbare' eller liknande utan lokala mätningar.

## 8. Prioriterad backlog i PR #1
P0: dynamisk enbilds-culling får aldrig aktiveras av misstag vid animation; temporal union.
P0: fast LOD baserad på minimum över klippet och stabila art-ID.
P1: kamera- och anim-ändringsvarningar, återställning vid fel.
P1: API-smoke + kort animationsrendering i faktiskt Bforartists.
P2: optimerat transparent bladverk, material-LOD, shadow-caster separation (endast om validerat).
P2: valfri animation-cache och datadriven profilbenchmark.
P3: avancerat fading-system och cellbaserad chunk-culling om det bevisligen ökar prestanda utan flimmer.

## 9. Definition av färdigt
Funktioner får betecknas implementerade efter granskad kod och tester på relevant nivå. Projektet är inte produktionsklart förrän verklig Bforartists 3.5.1-körning och kort sekvens visat PASS, kvalitetsregressionerna är granskade och speedup på samma maskin är redovisad. PR #1 förblir öppen tills användaren uttryckligen beslutar om merge.
