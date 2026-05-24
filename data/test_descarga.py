import yfinance as yf

ticker = "NQ=F"
df = yf.download(ticker, period="5d", interval="1m", progress=False)

print(f"Filas descargadas : {len(df)}")
print(f"Columnas          : {list(df.columns)}")
print("\nÚltimas 3 filas:")
print(df.tail(3))
