"""Ask the local LiteLLM gateway to answer with OpenAI, Gemini, or auto (OpenAI, falling back to Gemini)."""

import argparse
import sys

from openai import OpenAI

PROVIDERS = {"openai": "gpt", "gemini": "gemini", "auto": "auto"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=PROVIDERS, default="auto")
    parser.add_argument("--prompt", default="Explain what an LLM gateway does in one sentence.")
    parser.add_argument("--mock", action="store_true", help="Gateway returns a canned reply; no provider call or key needed.")
    args = parser.parse_args()

    # Dummy client key for the loopback-only, unauthenticated gateway.
    # The real OpenAI/Gemini keys stay in the gateway process.
    client = OpenAI(base_url="http://127.0.0.1:4000/v1", api_key="local-learning", timeout=90, max_retries=0)
    extra = {"mock_response": f"(mock reply from the '{PROVIDERS[args.provider]}' alias)"} if args.mock else None
    try:
        response = client.chat.completions.create(
            model=PROVIDERS[args.provider],
            messages=[{"role": "user", "content": args.prompt}],
            max_tokens=256,
            extra_body=extra,
        )
    except Exception as exc:
        # Show the provider's reason (no credits, bad key, ...); LiteLLM doesn't echo keys in errors.
        detail = getattr(exc, "message", str(exc))
        print(f"Gateway request failed ({type(exc).__name__}): {detail[:500]}", file=sys.stderr)
        if "no credits" in detail.lower() or "credits are depleted" in detail.lower():
            print("The provider account is out of credits; add billing for it, or use the other provider.", file=sys.stderr)
        return 1
    # response.model is the underlying model that actually answered (shows fallbacks).
    print(f"[answered by {response.model}]")
    print(response.choices[0].message.content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
