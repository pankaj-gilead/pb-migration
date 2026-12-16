import os

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx


FAMILY_RULES = {

    "PVA_AGREEMENT": {

        "PHARMACOVIGILANCE AGREEMENT": 10,
        "SAFETY DATA EXCHANGE": 5,
        "PRODUCT LABELING": 4,
        "RISK MANAGEMENT": 4,
        "SIGNAL MANAGEMENT": 4,
        "ICSR": 2,
        "PSUR": 2,
        "QPPV": 2
    },

    "SDEA": {

        "SAFETY DATABASE": 4,
        "DATABASE MIGRATION": 4,
        "DATABASE TRANSFER": 4,
        "DATABASE RECONCILIATION": 4
    },

    "ACRD": {

        "ALLOCATED COUNTRY RESPONSIBILITY": 10,
        "ALLOCATED COUNTRIES": 5,
        "DSUR": 4
    },

    "CTSRP_AGREEMENT": {

        "CLINICAL TRIAL SAFETY REPORTING": 10,
        "INVESTIGATOR": 2,
        "SERIOUS ADVERSE EVENT": 4
    },

    "WORK_ORDER": {

        "WORK ORDER": 10,
        "STATEMENT OF WORK": 10
    },

    "MPTL": {

        "MPTL": 10,
        "MATERIAL PRODUCT": 5
    }
}