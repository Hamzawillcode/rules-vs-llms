
from project_a.models import TaxInput
from project_a.tax_engine import RuleEngine, format_breakdown

engine = RuleEngine("2024-25")
inp = TaxInput(gross_salary=1500000, age_category="below_60")

new = engine.compute_regime(inp, "new")
print("New regime total tax:", new.total_tax)

print(format_breakdown(engine.calculate(inp)))
