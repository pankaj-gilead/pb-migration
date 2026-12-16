from collections import Counter
import json

with open(
    "repository/template_repository.json",
    "r",
    encoding="utf-8"
) as f:

    repo = json.load(f)

counter = Counter()

for item in repo:
    counter[
        item["template_type"]
    ] += 1

print(counter)
