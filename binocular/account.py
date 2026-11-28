import asyncio
from dataclasses import dataclass, field
import hashlib
import hmac

import httpx

from .bingx import REST


class KeychainCredentialError(ValueError):
    pass


@dataclass(frozen=True)
class Credentials:
    key: str = field(repr=False)
    secret: str = field(repr=False)


async def keychain_credentials():
    async def lookup(account):
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/security", "find-generic-password", "-s", "BinocularTradingTerminal",
            "-a", account, "-w", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), 15)
        except (asyncio.CancelledError, TimeoutError):
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise
        if process.returncode or not stdout.strip():
            raise KeychainCredentialError(
                f"macOS Keychain cannot read BinocularTradingTerminal / {account}. "
                "Create the item in your login keychain or allow access when macOS prompts."
            )
        return stdout.decode().strip()
    key = await lookup("bingx-read-key")
    secret = await lookup("bingx-read-secret")
    return Credentials(key, secret)


class AccountReader:
    def __init__(self, client: httpx.AsyncClient, clock, credentials: Credentials):
        self.client = client
        self.clock = clock
        self.credentials = credentials

    async def read(self, path, **parameters):
        return await self._request("GET", path, **parameters)

    async def _request(self, method, path, **parameters):
        params = dict(parameters, timestamp=await self.clock(), recvWindow=5000)
        # Keep the wire order identical to the canonical HMAC input.
        ordered = sorted(params.items())
        canonical = "&".join(f"{name}={value}" for name, value in ordered)
        signature = hmac.new(self.credentials.secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
        try:
            reply = await self.client.request(method, REST + path, params=[*ordered, ("signature", signature)],
                                          headers={"X-BX-APIKEY": self.credentials.key})
            reply.raise_for_status()
            result = reply.json()
            if str(result["code"]) != "0":
                raise ValueError(f"BingX request returned code {int(result['code'])}")
            return result["data"]
        except httpx.HTTPError as error:
            raise ValueError(f"BingX account request failed ({type(error).__name__})") from None

    async def positions(self):
        return await self.read("/openApi/swap/v2/user/positions")

    async def snapshot(self):
        return dict(
            balances=await self.read("/openApi/swap/v3/user/balance"),
            positions=await self.positions(),
            open_orders=await self.read("/openApi/swap/v2/trade/openOrders"),
            position_mode=await self.read("/openApi/swap/v1/positionSide/dual"),
        )
