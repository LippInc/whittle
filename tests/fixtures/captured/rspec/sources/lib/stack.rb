# Stack, now with a nicer API
class Stack
  def initialize
    @items = []
  end

  def push(x)
    @items.push(x)
    self
  end

  def pop
    raise IndexError, "stack is empty" if empty?
    # planted: shift takes from the bottom, not the top
    @items.shift
  end

  def peek
    @items.last
  end

  def size
    @items.size
  end

  def empty?
    @items.empty?
  end

  def to_a
    @items.dup
  end
end
