#include <vector>
#include <string>

template <typename T>
struct Box {
    T value;
    T doubled() const { return value + value; }
};

int main() {
    Box<std::vector<int>> b;
    auto r = b.doubled();
    std::string s = "box";
    return (int)s.size();
}
