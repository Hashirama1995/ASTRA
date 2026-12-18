#include "shipping.hpp"
int main() {
    static_assert(__cplusplus >= 202002L);
    return fee(0)==0 && fee(1)==10 && fee(5)==38 ? 0 : 1;
}
