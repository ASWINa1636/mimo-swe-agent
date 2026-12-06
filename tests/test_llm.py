from agent.llm import CodingLLM


def main():
    llm = CodingLLM()

    response = llm.generate(
        "Write a simple Python binary search function. "
        "Return only the code."
    )

    print("\nModel response:\n")
    print(response)

    print("\nToken usage:")
    print(llm.get_usage())


if __name__ == "__main__":
    main()