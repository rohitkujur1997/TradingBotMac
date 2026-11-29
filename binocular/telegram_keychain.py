"""Store the Telegram bot credential in the user's native login Keychain."""
import asyncio
import ctypes as c
import re
import sys

from .account import KeychainCredentialError

SERVICE = b"BinocularTradingTerminal"
ACCOUNT = b"telegram-bot-token"
NOT_FOUND = -25300


def valid_token(token):
    return isinstance(token, str) and len(token) <= 128 and re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token)


class TelegramKeychain:
    async def read(self):
        return await asyncio.to_thread(self._access)

    async def write(self, token):
        if not valid_token(token):
            raise KeychainCredentialError("Invalid Telegram bot token format")
        await asyncio.to_thread(self._access, token)

    @staticmethod
    def _access(token=None):
        if sys.platform != "darwin":
            raise KeychainCredentialError("Telegram credentials require macOS Keychain")
        security = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
        foundation = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        pointer = c.c_void_p
        uint = c.c_uint32
        ref = c.POINTER(pointer)
        identity = [pointer, uint, c.c_char_p, uint, c.c_char_p]
        security.SecKeychainFindGenericPassword.argtypes = identity + [c.POINTER(uint), ref, ref]
        security.SecKeychainAddGenericPassword.argtypes = identity + [uint, c.c_char_p, ref]
        security.SecKeychainItemModifyContent.argtypes = [pointer, pointer, uint, c.c_char_p]
        security.SecKeychainItemFreeContent.argtypes = [pointer, pointer]
        foundation.CFRelease.argtypes = [pointer]
        foundation.CFRelease.restype = None
        prefix = (None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT)
        size, data, item = uint(), pointer(), pointer()
        status = security.SecKeychainFindGenericPassword(
            *prefix, c.byref(size) if token is None else None,
            c.byref(data) if token is None else None, c.byref(item))
        try:
            if token is None and status == NOT_FOUND:
                return None
            if token is not None:
                encoded = token.encode("ascii")
                if status == NOT_FOUND:
                    status = security.SecKeychainAddGenericPassword(*prefix, len(encoded), encoded, None)
                elif status == 0:
                    status = security.SecKeychainItemModifyContent(item, None, len(encoded), encoded)
            if status:
                raise KeychainCredentialError(f"macOS Keychain denied access or is unavailable ({status})")
            if token is None:
                value = c.string_at(data, size.value).decode("ascii", errors="replace")
                if not valid_token(value):
                    raise KeychainCredentialError("The Telegram token in Keychain has an invalid format")
                return value
        finally:
            if data:
                security.SecKeychainItemFreeContent(None, data)
            if item:
                foundation.CFRelease(item)
