# Escavador Toolkit

Independent Python toolkit for the Escavador API, built on the official `escavador` SDK. Not affiliated with Escavador.

## Status

Pre-release development (0.1.0). Not yet published to PyPI.

## Scope

- CPF process search with automatic pagination and header/full movement history modes.
- Inclusion/exclusion filters for involved parties, process type and description.
- Explicit CPF and process monitoring, including monitoring filtered results.
- Credit safeguards, partial failure reporting, JSON and optional pandas export.

## Architecture

Use composition around the official SDK; implement direct V2 HTTP calls only for verified gaps. No Murabei dependency. No People Analytics dependency.

## Safety

Never commit credentials or real CPF fixtures. No automatic monitoring or retries of potentially billable operations. Use mocked tests before live integration.

## Release

Target distribution: `escavador-toolkit` (availability pending verification). Import: `escavador_toolkit`. MIT license planned. Publication requires explicit approval.
