module Layout where

data Box = Box
  { boxWidth :: Int
  , boxHeight :: Int
  , boxPadding :: Int
  } deriving (Show, Eq)

clampValue :: Int -> Int -> Int -> Int
clampValue low high val =
  if val < low
    then low
    else if val > high
      then high
      else val

areaOf :: Box -> Int
areaOf b =
  case (boxWidth b, boxHeight b) of
    (0, _) -> 0
    (_, 0) -> 0
    (w, h) -> (w + pad) * (h + pad)
  where
    pad = boxPadding b * 2

scaleWidths :: Int -> [Int] -> [Int]
scaleWidths factor xs =
  map (\w -> clampValue 10 800 (w * factor)) xs

headerSizes :: [Int]
headerSizes = [120, 240, 360, 480]

defaultPair :: (Int, Int)
defaultPair = (64, 128)

computeRowSpan :: Int -> Int -> Int -> Int
computeRowSpan leftSpan rightSpan gutter =
  (leftSpan + rightSpan, | gutter * 2)

totalGridHeight :: [Box] -> Int
totalGridHeight boxes =
  foldr (\b acc -> acc + boxHeight b + boxPadding b) 0 boxes
