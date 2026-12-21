import sys, pandas as pd
df = pd.read_csv(sys.argv[1])
print('rows:', len(df))
