# Fassadenfoto-Test: Sophienstraße 5, Pilotgebäude im Hof

Der Job `photos` in `.github/workflows/dayz-one-building.yml` führt eine **echte Anfrage an Wikimedia Commons** aus. Er benutzt den vermessenen LoD2-Ursprung des Hauses `DEBE01YYK00005P3`, transformiert EPSG:25833 → WGS84 und sucht Foto-Dateien im Umkreis von 180 m. Zusätzlich werden vier klar benannte Commons-Dateien für die Sophienstraße abgefragt.

## Was als Ergebnis entsteht

- `candidate-sheet.png`: Bildübersicht aus heruntergeladenen Commons-Vorschaubildern, mit Status und vereinfachter Zuschreibung.
- `candidates.json`: Titel, Wikimedia-Dateiseite, URL des Vorschaubilds, Autor, CC-Lizenz, Quellenbeschreibung, Bewertung und Erklärung der verbleibenden Unsicherheit.
- **Nie** ein bestätigter Wandabgleich nur anhand einer Adresse, GPS-Kamera-Position oder der Dateibeschreibung.

## Aussagekräftiger Negativtest

Die öffentlich lizenzierte Datei `Facade brick building i Sophienstrasse Berlin-Mitte.jpg` zeigt laut Commons-Dateibeschreibung das Gebäude **Sophienstraße 8**. Wenn sie bei der Umkreissuche auftaucht, klassifiziert der Algorithmus sie als `other_address`, statt die Backsteinfassade unserem Gebäude zuzuordnen. Ein Straßenfoto mit Hausnummer **5** wird höchstens `same_address_unmatched` — der bisher gewählte LoD2-Baukörper ist ein rückwärtiger Gebäudeteil und keine sicher zugeordnete Straßenfassade.

Unterschiedliche Creative-Commons-Lizenzen erlauben unterschiedliche Bearbeitung und Weitergabe. Das Feld `approved_for_game` steht grundsätzlich auf `false`, bis die geplante Weiterverwendung ausdrücklich geprüft wird. Fotos werden nur als temporäre Vorschaubilder benutzt. **Es wird noch keine fremde Fototextur in das Modell gepackt.**

## Nächster entscheidender Schritt

Um eine echte Fassadenprojektion nachzuweisen, sind für eine der beiden offenen Hofseiten erforderlich: ein eindeutig der Wand zugeordnetes Bild, Kamerapose oder mindestens vier korrespondierende 2D/3D-Merkmale, nachvollziehbare Bildrechte und ein Reprojektionsfehler-Grenzwert. Erst dann darf ein `facade_id` als registriert gelten und die Konstruktion/UV-Projektion auslösen.

[Commons: Häuser in der Sophienstraße](https://commons.wikimedia.org/wiki/Category:Houses_in_Sophienstra%C3%9Fe_(Berlin-Mitte)) · [Commons: Umkreissuche](https://commons.wikimedia.org/wiki/Commons:Search_by_location)
