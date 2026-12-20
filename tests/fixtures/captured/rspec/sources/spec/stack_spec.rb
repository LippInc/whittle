require_relative "../lib/stack"

RSpec.describe Stack do
  let(:s) { Stack.new }

  it "starts empty" do
    expect(s).to be_empty
  end

  it "pops in LIFO order" do
    s.push(1); s.push(2); s.push(3)
    expect([s.pop, s.pop, s.pop]).to eq([3, 2, 1])
  end

  it "peeks without removing" do
    s.push(:a)
    expect(s.peek).to eq(:a)
    expect(s.size).to eq(1)
  end

  it "raises on pop of empty" do
    expect { s.pop }.to raise_error(IndexError, /empty/)
  end
end
