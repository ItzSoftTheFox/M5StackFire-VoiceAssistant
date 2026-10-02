"""Inspect NVIDIA model availability or make one small diagnostic text request."""

import argparse

from openai import OpenAI

try:
    from .doctor import load_settings
except ImportError:
    from doctor import load_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', help='Test this model with a short Czech response.')
    args = parser.parse_args()
    settings = load_settings()
    key = (settings.get('NVIDIA_API_KEY') or '').strip()
    if not key:
        print('Missing NVIDIA_API_KEY in pc_gateway/.env.')
        return 1
    with OpenAI(base_url='https://integrate.api.nvidia.com/v1', api_key=key,
                timeout=20, max_retries=0) as client:
        if args.model:
            options = {}
            if args.model == 'nvidia/nemotron-3.5-lightning-30b-a3b':
                options['extra_body'] = {'chat_template_kwargs': {'enable_thinking': False}}
            response = client.chat.completions.create(
                model=args.model,
                messages=[
                    {'role': 'system', 'content': 'Odpovídej stručně česky, bez rozvažování.'},
                    {'role': 'user', 'content': 'Napiš jednu krátkou větu: hlasový asistent je připraven.'},
                ],
                max_tokens=80,
                temperature=0.2,
                **options,
            )
            text = response.choices[0].message.content
            if not text or not text.strip():
                raise RuntimeError('The model returned no spoken response text.')
            print('Model:', args.model)
            print('Response:', text)
        else:
            models = client.models.list()
            for model in sorted(models.data, key=lambda item: item.id):
                if any(word in model.id.lower() for word in ('llama', 'nemotron', 'mistral', 'qwen')):
                    print(model.id)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(type(error).__name__ + ': ' + str(error))
        raise SystemExit(1)
