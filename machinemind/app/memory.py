
import os
from typing import Any

try:
    from hindsight_client import Hindsight
except Exception:
    Hindsight = None


class MemoryService:
    """Async adapter around the Hindsight Python client."""

    def __init__(self) -> None:
        self.base_url = os.getenv(
            "HINDSIGHT_BASE_URL",
            "https://api.hindsight.ai"
        )
        self.api_key = os.getenv("HINDSIGHT_API_KEY") or None

        self.required = (
            os.getenv("REQUIRE_HINDSIGHT", "false").lower() == "true"
        )

        self.client = None
        self.error = None

        if Hindsight is None:
            self.error = "hindsight-client is not installed"
            return

        if not self.api_key:
            self.error = "HINDSIGHT_API_KEY is missing"
            return

        try:
            self.client = Hindsight(
                base_url=self.base_url,
                api_key=self.api_key
            )
        except Exception as exc:
            self.error = str(exc)

    @property
    def available(self) -> bool:
        return self.client is not None

    async def retain(
        self,
        bank_id: str,
        content: str,
        context: str = ""
    ) -> bool:
        if not self.client:
            if self.required:
                raise RuntimeError(
                    "Hindsight unavailable: " + str(self.error)
                )
            return False

        await self.client.aretain(
            bank_id=bank_id,
            content=content,
            context=context or None
        )
        return True

    async def recall(
        self,
        bank_id: str,
        query: str
    ) -> list[dict[str, Any]]:
        if not self.client:
            if self.required:
                raise RuntimeError(
                    "Hindsight unavailable: " + str(self.error)
                )
            return []

        response = await self.client.arecall(
            bank_id=bank_id,
            query=query,
            budget="mid"
        )

        items = []

        for item in getattr(response, "results", []) or []:
            items.append({
                "text": getattr(item, "text", str(item)),
                "type": getattr(item, "type", "memory"),
                "source": bank_id,
            })

        return items

    def status(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "base_url": self.base_url,
            "error": self.error,
            "required": self.required,
        }
