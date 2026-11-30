test_average fails because average() uses floor division (//), so sum / count is rounded down: [1, 2] gives 1 instead of 1.5.
