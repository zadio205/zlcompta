---
title: "OCR gratuit hybride"
description: "Comment ZLCompta lit les factures sans service payant."
sidebar:
  order: 4
---

L'OCR de la [GED](../../production/ged-ocr/) fonctionne sans abonnement. ZLCompta choisit le meilleur moteur disponible sur la machine, dans cet ordre :

1. **Factur-X** : si le PDF contient un XML Factur-X, les données sont lues directement, sans OCR.
2. **Apple Vision** (macOS) : le moteur de reconnaissance de texte du Mac, intégré à l'application.
3. **RapidOCR** (ONNX), s'il est installé.
4. **Tesseract** (français) : livré avec l'application Windows et l'image Docker. Ailleurs, s'il est installé.
5. À défaut, le **texte du PDF** seul.

Une pièce dont aucun texte n'a pu être tiré est signalée **non lue** : ses champs restent vides, à saisir d'après le document.

Le moteur utilisé s'affiche dans la GED. L'[Agent IA](../agent-ia/) peut aussi compléter la lecture si l'option est activée.
