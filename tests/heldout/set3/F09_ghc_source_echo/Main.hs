module Main where

import Data.List (sortOn)

rateTable :: [(String, Double)]
rateTable =
  [ ("alpha", 0.10)
  , ("beta", 0.20)
  , ("gamma", 0.30)
  ]

main :: IO ()
main = do
  let ranked = sortOn snd rateTable
  print (computeMonthlyInterest ranked)
