system Foo {
  store DataStore : String
  stream Notify : String
  entity Bar {
    count: Int
  }
  contract C() {
    onExecute {
    }
  }
  seam S {
    onRun {
      invoke ProcessNext()
    }
  }
  import patch P {
    code "hi"
  }
  surface Web : Html {
  }
}
