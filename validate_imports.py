libs = [
    "yfinance",
    "pandas",
    "numpy",
    "matplotlib",
    "plotly",
    "streamlit",
    "dotenv",
    "sklearn",
    "tensorflow",
    "xgboost",
    "pandas_ta",
    "joblib",
    "apscheduler",
]

ok, fail = [], []
for lib in libs:
    try:
        __import__(lib)
        ok.append(lib)
    except ImportError as e:
        fail.append((lib, str(e)))

print(f"\n OK ({len(ok)}): {', '.join(ok)}")
if fail:
    print(f"\n FALLÓ ({len(fail)}):")
    for name, err in fail:
        print(f"  - {name}: {err}")
else:
    print("\nTodas las librerías importaron correctamente.")
