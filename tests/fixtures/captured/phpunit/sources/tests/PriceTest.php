<?php
declare(strict_types=1);

use PHPUnit\Framework\TestCase;

require_once __DIR__ . '/../src/Price.php';

final class PriceTest extends TestCase
{
    public function testNetToGross(): void
    {
        $this->assertSame(1190, Price::gross(1000));
    }

    public function testFormatsEuros(): void
    {
        $this->assertSame('12,50 EUR', Price::format(1250));
    }

    public function testSplitsEvenly(): void
    {
        $this->assertSame([334, 333, 333], Price::split(1000, 3));
    }

    public function testRejectsZeroParts(): void
    {
        $this->expectException(InvalidArgumentException::class);
        Price::split(1000, 0);
    }
}
