<?php

namespace App\Modules\Sap\Domain\Columns;

/**
 * One column of a part as the robot sends it (docs/contrato-robot.md,
 * sections 5.2, 6 and 10). Required columns are the bold ones of the contract
 * and the key; they can never arrive null or empty.
 */
final readonly class Column
{
    private function __construct(
        public string $name,
        public ColumnType $type,
        public bool $required,
        // The maximum length of a text column, in characters.
        public ?int $length = null,
        // The minimum value of an integer column.
        public ?int $min = null,
        // A header may leave the column out (contract section 4.2); its values are then null.
        public bool $omittable = false,
        // The only texts a text column accepts, exactly; null accepts any.
        /** @var list<string>|null */
        public ?array $values = null,
    ) {}

    /**
     * @param  list<string>|null  $values  The only texts accepted, exactly.
     */
    public static function text(string $name, int $length = 255, bool $required = false, ?array $values = null, bool $omittable = false): self
    {
        return new self($name, ColumnType::Text, $required, length: $length, omittable: $omittable, values: $values);
    }

    public static function integer(string $name, bool $required = false, ?int $min = null): self
    {
        return new self($name, ColumnType::Integer, $required, min: $min);
    }

    public static function decimal(string $name, bool $required = false, bool $omittable = false): self
    {
        return new self($name, ColumnType::Decimal, $required, omittable: $omittable);
    }

    public static function quantity(string $name, bool $required = false, bool $omittable = false): self
    {
        return new self($name, ColumnType::Quantity, $required, omittable: $omittable);
    }

    public static function boolean(string $name, bool $required = false, bool $omittable = false): self
    {
        return new self($name, ColumnType::Boolean, $required, omittable: $omittable);
    }

    public static function date(string $name, bool $required = false): self
    {
        return new self($name, ColumnType::Date, $required);
    }

    public static function dateTime(string $name, bool $required = false): self
    {
        return new self($name, ColumnType::DateTime, $required);
    }
}
