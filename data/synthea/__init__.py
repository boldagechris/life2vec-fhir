"""Synthea (synthetichealth/synthea, Apache-2.0) as a second, clinical synthetic data source.

Synthea simulates US patients with coded clinical histories (SNOMED CT, RxNorm, CVX). It runs
pinned and offline; its CSV export is converted to the ``synthea-clinical/1`` event schema the
model pipeline reads, and its FHIR bundles are kept as the clinical input record for HAPI.
"""
