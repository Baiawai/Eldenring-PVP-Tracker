"""Synthetic routes for transport tests; no server contract is required."""
from unittest.mock import patch
from application import service_contract


def contract_patch():
    routes = {operation: '/fixture/' + operation.split(':')[1] +
              ('/{id}' if operation in service_contract.PARAMETERIZED else '')
              for operation in service_contract.OPERATIONS}
    return patch.object(service_contract, '_load_contract', return_value=(1, routes))
