ZLCompta — Installation Windows
===============================

Configuration requise : Windows 10 (version 1809 ou plus récente) ou Windows 11, 64 bits.

1. Double-cliquez sur « ZLCompta-<version>-Windows-x64-Setup.exe ».
2. Si Windows SmartScreen affiche « Windows a protégé votre ordinateur » :
   cliquez sur « Informations complémentaires » puis « Exécuter quand même ».
   (L'installeur n'est pas encore signé par un certificat éditeur.)
3. Suivez l'assistant. Aucun droit administrateur n'est nécessaire :
   ZLCompta s'installe dans %LOCALAPPDATA%\Programs\ZLCompta.
4. Lancez ZLCompta depuis le menu Démarrer ou l'icône du Bureau.

Le composant Microsoft Edge WebView2 (affichage de l'interface) est installé
automatiquement s'il manque.

Vos données comptables :
- Toutes vos données (base SQLite, pièces GED, millésimes fiscaux, sauvegardes)
  restent sur votre PC dans :
    %LOCALAPPDATA%\ZLCompta
- Elles sont conservées lors des mises à jour et même après désinstallation.
- Menu Aide > Rechercher des mises à jour… : ZLCompta vérifie les releases
  GitHub, contrôle le SHA-256, installe la nouvelle version et se relance.
- Utilisez le bouton « Sauvegarde » de la barre supérieure pour exporter ou
  restaurer une archive complète (.zip ou .db) à tout moment.
