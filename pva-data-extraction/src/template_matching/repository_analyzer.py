import json
from collections import defaultdict

REPOSITORY_FILE = "repository/template_repository.json"

with open(
    REPOSITORY_FILE,
    "r",
    encoding="utf-8"
) as f:

    repository = json.load(f)

family_counts = defaultdict(int)

for template in repository:

    template_type = template.get(
        "template_type",
        "UNKNOWN"
    )

    family_counts[
        template_type
    ] += 1

print("\nTEMPLATE FAMILY REPORT")
print("=" * 60)

for family, count in sorted(
    family_counts.items(),
    key=lambda x: x[1],
    reverse=True
):

    print(
        f"{family:<25} {count}"
    )

print("\nUNKNOWN TEMPLATES")
print("=" * 60)

for template in repository:

    if (
        template.get(
            "template_type"
        ) == "UNKNOWN"
    ):

        print(
            template[
                "template_name"
            ]
        )
