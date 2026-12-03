from tdmodel.inputs import load_inputs, balance

inp = load_inputs("inputs")
inp["greedy"] = True
balance(inp)

b = inp["balance"]
soc = inp["soc"]

shortfalls = b[b["unserved_mw"] > 0.01]

print("\nSHORTFALL BY MONTH (MWh):")
print(shortfalls["unserved_mw"].resample("ME").sum().round(1))

print("\nLARGEST SHORTFALL HOURS:")
worst = shortfalls.nlargest(10, "unserved_mw")
print(worst[["load_mw", "unserved_mw"]].round(2))

print("\nBATTERY SOC DURING THOSE HOURS:")
print(soc.loc[worst.index].round(1).to_string())