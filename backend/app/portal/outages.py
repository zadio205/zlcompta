"""Espaces en panne : prévient par e-mail celui qui héberge le portail (ZLCOMPTA_MAJ_EMAIL), une fois à la panne, une fois au retour."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Callable

from fastapi import HTTPException

from ..services import mailer

logger = logging.getLogger("zlcompta.portail")

# Un espace qui redémarre seul en quelques minutes ne mérite pas d'e-mail
WAIT_SECONDS = float(os.environ.get("ZLCOMPTA_PANNE_ATTENTE", "300"))


class Outages:
    def __init__(self, name_of: Callable[[str], str]):
        self._name_of = name_of
        self._since: dict[str, float] = {}
        self._told: set[str] = set()
        self._mail: asyncio.Task | None = None

    @property
    def down(self) -> int:
        return len(self._since)

    def note(self, failed: list[str]) -> None:
        """Appelé après chaque tour des espaces, avec ceux qui ne démarrent pas."""
        now = time.monotonic()
        self._since = {slug: self._since.get(slug, now) for slug in failed}
        # Un envoi à la fois : ce qui change pendant ce temps part au tour suivant
        if self._mail is not None and not self._mail.done():
            return
        new = [s for s, since in self._since.items() if s not in self._told and now - since >= WAIT_SECONDS]
        back = [s for s in self._told if s not in self._since]
        if new or back:
            self._mail = asyncio.create_task(self._tell(new, back))

    async def _tell(self, new: list[str], back: list[str]) -> None:
        address = os.environ.get("ZLCOMPTA_MAJ_EMAIL", "").strip()
        lines = [f"Ne démarre plus : {self._name_of(s)} ({s})" for s in new] + [f"Fonctionne à nouveau : {self._name_of(s)} ({s})" for s in back]
        for line in lines:
            logger.warning(line)
        if address and mailer.is_configured():
            text = "\n".join(lines)
            if new:
                text += "\n\nLes autres espaces continuent de fonctionner. Détail sur le serveur : logs/demarrage.log, dans le dossier de l'espace."
            try:
                await asyncio.to_thread(mailer.send, address, "ZLCompta : un espace est en panne" if new else "ZLCompta : tout est rétabli", text)
            except HTTPException:
                return  # nouvel essai au tour suivant
        self._told = (self._told | set(new)) - set(back)
