# Native Kollisionsprüfung der Charlottenburger Brückenplatte

Der Modus `--check-bridge-structure-source` liest den versiegelten MLOD-Entwurf. Er kontrolliert die drei Kollisionsstufen, die benannten Komponenten und deren geschlossene konvexe Körper. Der getrennte Modus `--bridge-structure` vergleicht dieselben Körper mit einer nativ kompilierten ODOL-v56-Datei. Geänderte Indizes, zyklische Eckreihenfolgen und die bekannte Umkehr der Eckrichtung im Compiler werden berücksichtigt. Alle Positionswerte der gespeicherten Float32-Punkte sowie die Zuordnung der gerichteten Flächen müssen übereinstimmen. Beide Modi verwerfen eine Roadway-Stufe. Der native Modus dokumentiert den unveränderten Ursprung und die Prüfsummen beider Modelle.

```bash
verify_city_odol --check-bridge-structure-source /pfad/zur/quelle/manifest.json
verify_city_odol --bridge-structure /pfad/zur/quelle/manifest.json /pfad/zur/nativen/ausgabe
```

Der zweite Aufruf benötigt ein tatsächlich kompiliertes Modell. Die Prüfung kontrolliert die Modelldatei ohne Platzierung in einer Welt und ohne Spielstart. [Rust-Prüfer](../native_build/verify_city_odol.rs)

Der Quelltest bestätigte pro Kollisionsstufe 160 Flächen und 32 geschlossene konvexe Körper mit insgesamt 4.104,167878 m³. Der Test lehnte sowohl den editierbaren Roadway-Prüffall als auch ein vorhandenes echtes ODOL mit Roadway ab. Die bisherige native Brückenprüfung akzeptierte die vorhandene Potsdamer Testbrücke weiterhin. [Vorprüfungsbeleg](fixtures/charlottenburg_kaiser_friedrich/structure-verifier-preflight.json)
