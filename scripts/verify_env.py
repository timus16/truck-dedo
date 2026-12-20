"""Verify environment variables are set (required and optional)."""

import os
import sys

REQUIRED = [
    "DATABASE_URL",
    "WHATSAPP_TOKEN",
    "WHATSAPP_PHONE_NUMBER_ID",
    "WHATSAPP_VERIFY_TOKEN",
]

OPTIONAL = [
    "POSTHOG_API_KEY",
    "WHATSAPP_APP_SECRET",
    "INGEST_TOKEN",
    "RENDER_DEPLOY_HOOK_URL",
    "FLY_API_TOKEN",
]


def mask(value: str) -> str:
    if len(value) <= 4:
        return "*" * len(value)
    return value[:4] + "*" * (len(value) - 4)


def main() -> int:
    print("=" * 60)
    print("Truck Dede - Environment Variable Report")
    print("=" * 60)

    print("\nREQUIRED:")
    all_required_ok = True
    for var in REQUIRED:
        val = os.environ.get(var, "")
        if val:
            print(f"  {var:<30} SET    ({mask(val)})")
        else:
            print(f"  {var:<30} UNSET")
            all_required_ok = False

    print("\nOPTIONAL:")
    for var in OPTIONAL:
        val = os.environ.get(var, "")
        if val:
            print(f"  {var:<30} SET    ({mask(val)})")
        else:
            print(f"  {var:<30} UNSET")

    print()
    if all_required_ok:
        print("All required environment variables are set.")
    else:
        print("WARNING: Some required environment variables are missing.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
