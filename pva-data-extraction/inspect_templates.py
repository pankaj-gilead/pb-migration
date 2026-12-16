import json

with open(
    "repository/template_repository.json",
    "r",
    encoding="utf-8"
) as f:

    templates = json.load(f)

for template in templates:

    print("\n" + "=" * 80)
    print(template["template_name"])
    print("TYPE:", template["template_type"])

    for heading in template.get(
        "headings",
        []
    )[:10]:

        print("  ", heading)