"""Day 1 smoke test: can this AWS account call the chosen Claude model on Bedrock,
with text and with an image?

The account is chosen by AWS_PROFILE (there is no default profile on purpose):
    $env:AWS_PROFILE = "class"
    python tools/check_bedrock.py --model <model-or-inference-profile-id>
    python tools/check_bedrock.py --model <id> --image path\\to\\photo.jpg

Prints the account it is using first, so a wrong-account run is obvious.
"""
import argparse
import mimetypes
import os
import sys
import time

import boto3
from botocore.exceptions import ClientError, NoCredentialsError

FORMATS = {"image/jpeg": "jpeg", "image/png": "png", "image/gif": "gif", "image/webp": "webp"}


def converse(client, model_id, content):
    start = time.perf_counter()
    resp = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": content}],
        inferenceConfig={"maxTokens": 200, "temperature": 0},
    )
    elapsed = time.perf_counter() - start
    text = "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
    usage = resp.get("usage", {})
    print(f"  reply   : {text.strip()}")
    print(f"  tokens  : in={usage.get('inputTokens')} out={usage.get('outputTokens')}  ({elapsed:.1f}s)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, help="Bedrock model ID or inference profile ID")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    parser.add_argument("--image", help="optional photo to test image input")
    args = parser.parse_args()

    profile = os.environ.get("AWS_PROFILE")
    if not profile:
        sys.exit("AWS_PROFILE is not set. Run:  $env:AWS_PROFILE = \"class\"   (or \"personal\")")

    try:
        session = boto3.Session(region_name=args.region)
        identity = session.client("sts").get_caller_identity()
        print(f"Profile : {profile}\nAccount : {identity['Account']}\nCaller  : {identity['Arn']}")
        print(f"Region  : {args.region}\nModel   : {args.model}\n")
        client = session.client("bedrock-runtime")

        print("Text test")
        converse(client, args.model, [{"text": "Reply with exactly: Bedrock text OK"}])

        if args.image:
            mime = mimetypes.guess_type(args.image)[0]
            if mime not in FORMATS:
                sys.exit(f"Unsupported image type {mime!r}; use jpeg, png, gif or webp.")
            with open(args.image, "rb") as f:
                data = f.read()
            print("\nImage test")
            converse(client, args.model, [
                {"image": {"format": FORMATS[mime], "source": {"bytes": data}}},
                {"text": "In one sentence, describe what this photo shows."},
            ])
        print("\nAll checks passed.")
    except NoCredentialsError:
        sys.exit(f"No credentials for profile {profile!r}. Check ~/.aws/credentials.")
    except ClientError as err:
        e = err.response["Error"]
        sys.exit(f"\nFAILED  {e['Code']}: {e['Message']}")


if __name__ == "__main__":
    main()
