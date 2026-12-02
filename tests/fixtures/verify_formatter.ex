defmodule FixtureFormatter do
  use GenServer

  def init(_opts), do: {:ok, nil}

  def handle_cast({:test_finished, %ExUnit.Test{state: state, name: name, time: time}}, data) do
    if is_nil(state) or match?({:excluded, _}, state), do: IO.puts("fixture:#{name}|#{time || 0}")
    {:noreply, data}
  end

  def handle_cast(_event, data), do: {:noreply, data}
end
