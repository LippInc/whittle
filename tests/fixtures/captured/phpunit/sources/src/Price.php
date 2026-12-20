<?php
declare(strict_types=1);

/** Price helpers (v2). */
final class Price
{
    public static function gross(int $net): int
    {
        $factor = 1.19;
        return (int) round($net * $factor);
    }

    public static function format(int $cents): string
    {
        $euros = intdiv($cents, 100);
        return sprintf('%d,%02d EUR', $euros, $cents % 100);
    }

    public static function split(int $cents, int $parts): array
    {
        if ($parts < 1) {
            throw new InvalidArgumentException('parts must be positive');
        }
        $base = intdiv($cents, $parts);
        $rest = $cents % $parts;
        $out = [];
        for ($i = 0; $i < $parts; $i++) {
            // planted: remainder goes to the last part instead of the first ones
            $out[] = $base + ($i >= $parts - $rest ? 1 : 0);
        }
        return $out;
    }
}
