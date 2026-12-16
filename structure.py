from pathlib import Path

# Root project folder
ROOT = Path("pva-data-extraction")

# Directories to create
directories = [
    "config",
    "templates/downloaded_templates",
    "documents/downloaded_contracts",
    "repository",
    "output/logs",
    "src/sharepoint",
    "src/template_matching",
    "src/extraction",
    "src/processing",
    "src/utils",
]

# Files to create
files = [
    "config/metadata_mapping.json",
    "config/extraction_rules.json",
    "config/sharepoint_config.json",

    "repository/template_repository.json",

    "output/extraction_results.csv",
    "output/extraction_results.json",

    "src/sharepoint/sp_reader.py",
    "src/sharepoint/sp_writer.py",

    "src/template_matching/build_template_repository.py",
    "src/template_matching/template_matcher.py",

    "src/extraction/metadata_extractor.py",
    "src/extraction/keyword_extractor.py",
    "src/extraction/finance_extractor.py",
    "src/extraction/terms_extractor.py",
    "src/extraction/resource_extractor.py",

    "src/processing/bulk_processor.py",
    "src/processing/result_builder.py",

    "src/utils/docx_parser.py",
    "src/utils/pdf_parser.py",
    "src/utils/logger.py",

    "main.py"
]

# Create directories
for directory in directories:
    dir_path = ROOT / directory
    dir_path.mkdir(parents=True, exist_ok=True)
    print(f"[DIR ] Created: {dir_path}")

# Create files
for file in files:
    file_path = ROOT / file

    if not file_path.exists():
        file_path.touch()

        # Initialize JSON files
        if file_path.suffix == ".json":
            file_path.write_text("{}", encoding="utf-8")

        # Initialize CSV files
        elif file_path.suffix == ".csv":
            file_path.write_text("", encoding="utf-8")

        # Add starter comments to Python files
        elif file_path.suffix == ".py":
            file_path.write_text(
                f'"""\n{file_path.name}\n"""\n',
                encoding="utf-8"
            )

        print(f"[FILE] Created: {file_path}")
    else:
        print(f"[SKIP] Exists: {file_path}")

print("\nProject structure created successfully!")