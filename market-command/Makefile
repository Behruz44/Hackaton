.PHONY: ci fixtures freeze-contracts power

ci:
	python scripts/ci.py

fixtures:
	python -m mc_contracts.build_fixtures

# Выполняет только владелец W0 при смене версии контрактов.
freeze-contracts:
	python scripts/seal.py commit contracts mc_contracts/contracts.schema.json mc_contracts/validate.py mc_contracts/calc.py mc_contracts/hashing.py mc_contracts/__init__.py

power:
	python protocol/power_analysis.py
